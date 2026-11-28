"""把 Canva 匯出的 pptx 裡嵌入的字型剝掉，commit 前跑一次。

為什麼要這支：
    Canva 匯出 PowerPoint 時會把整套中文字型（上萬個字形）嵌進檔案。一份八頁的
    簡報因此從 3 MB 變成 25 MB，而且每份簡報都各塞一次。pptx 是二進位檔，git 不做
    差分壓縮，每 commit 一次就是完整一份永久留在歷史裡——之後刪檔也拿不回來。

    剝掉之後投影片照常開啟，只是在沒裝那套字型的電腦上改用系統字型渲染。Canva 上
    的設計才是母版（報告時用 Canva 投），repo 裡這份是存檔用的。

安全設計：
    預設不改原檔，輸出到 <原檔名>-nofonts.pptx。要覆寫得明寫 --in-place。
    剝完會重新打開檔案做完整性檢查：所有 r:id 參照都要指得到、所有關聯目標都要存在。
    檢查不過就不產出檔案。

用法：
    python tools/strip_pptx_fonts.py ppt/week12/Week12專題報告.pptx
    python tools/strip_pptx_fonts.py ppt/**/*.pptx --in-place
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import tempfile
import zipfile

FONT_DIR = "ppt/fonts/"
FONT_REL_TYPE = "/font"

# <p:embeddedFontLst> … </p:embeddedFontLst>，整塊拿掉
EMBEDDED_FONT_LST = re.compile(
    rb"<p:embeddedFontLst>.*?</p:embeddedFontLst>", re.DOTALL
)
# 自閉合的空清單也一併處理
EMBEDDED_FONT_LST_EMPTY = re.compile(rb"<p:embeddedFontLst\s*/>")
# [Content_Types].xml 裡 fntdata 的預設型別宣告
FNTDATA_DEFAULT = re.compile(rb'<Default[^>]*Extension="fntdata"[^>]*/>')


def _font_rel_ids(rels: bytes) -> set[bytes]:
    """找出 presentation.xml.rels 裡所有指向字型的 Relationship Id。"""
    ids = set()
    for m in re.finditer(rb"<Relationship\b[^>]*/>", rels):
        tag = m.group(0)
        if FONT_REL_TYPE.encode() in _attr(tag, b"Type") or _attr(
            tag, b"Target"
        ).startswith(b"fonts/"):
            ids.add(_attr(tag, b"Id"))
    return {i for i in ids if i}


def _attr(tag: bytes, name: bytes) -> bytes:
    m = re.search(name + rb'="([^"]*)"', tag)
    return m.group(1) if m else b""


def _drop_font_rels(rels: bytes, ids: set[bytes]) -> bytes:
    def keep(m: "re.Match[bytes]") -> bytes:
        return b"" if _attr(m.group(0), b"Id") in ids else m.group(0)

    return re.sub(rb"<Relationship\b[^>]*/>", keep, rels)


def strip(src: str, dst: str) -> tuple[int, int, int]:
    """回傳 (原大小, 新大小, 剝掉幾個字型檔)。寫到 dst。"""
    zin = zipfile.ZipFile(src)
    names = zin.namelist()
    fonts = [n for n in names if n.startswith(FONT_DIR)]
    if not fonts:
        zin.close()
        raise SystemExit(f"{src}：沒有嵌入字型，不需要處理")

    rels_name = "ppt/_rels/presentation.xml.rels"
    rel_ids = _font_rel_ids(zin.read(rels_name)) if rels_name in names else set()

    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            n = info.filename
            if n in fonts:
                continue
            data = zin.read(n)
            if n == "ppt/presentation.xml":
                data = EMBEDDED_FONT_LST.sub(b"", data)
                data = EMBEDDED_FONT_LST_EMPTY.sub(b"", data)
            elif n == rels_name:
                data = _drop_font_rels(data, rel_ids)
            elif n == "[Content_Types].xml":
                data = FNTDATA_DEFAULT.sub(b"", data)
            # 保留原本的壓縮方式與時間戳，diff 才不會到處都是雜訊
            zout.writestr(info, data)
    zin.close()
    return os.path.getsize(src), os.path.getsize(dst), len(fonts)


def verify(path: str) -> list[str]:
    """重新打開檔案做完整性檢查，回傳問題清單（空 = 通過）。"""
    problems: list[str] = []
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile as e:
        return [f"不是有效的 zip：{e}"]

    if (bad := z.testzip()) is not None:
        problems.append(f"壓縮檔內容毀損：{bad}")

    names = set(z.namelist())
    if "ppt/presentation.xml" not in names:
        problems.append("缺少 ppt/presentation.xml")
        return problems

    if any(n.startswith(FONT_DIR) for n in names):
        problems.append("還有字型檔沒剝乾淨")

    # 1. presentation.xml 用到的每個 r:id 都要在 rels 裡找得到
    pres = z.read("ppt/presentation.xml")
    if b"embeddedFontLst" in pres:
        problems.append("presentation.xml 還留著 embeddedFontLst")
    used = set(re.findall(rb'r:id="([^"]+)"', pres))

    rels_name = "ppt/_rels/presentation.xml.rels"
    rels = z.read(rels_name) if rels_name in names else b""
    declared = {
        _attr(m.group(0), b"Id") for m in re.finditer(rb"<Relationship\b[^>]*/>", rels)
    }
    if dangling := used - declared:
        problems.append(
            "presentation.xml 參照了不存在的關聯："
            + ", ".join(sorted(d.decode() for d in dangling))
        )

    # 2. 每個關聯的目標檔案都要真的在檔案裡（外部連結除外）
    for m in re.finditer(rb"<Relationship\b[^>]*/>", rels):
        tag = m.group(0)
        if _attr(tag, b"TargetMode") == b"External":
            continue
        target = _attr(tag, b"Target").decode()
        resolved = os.path.normpath(os.path.join("ppt", target)).replace("\\", "/")
        if resolved not in names:
            problems.append(f"關聯指向不存在的檔案：{target}")

    z.close()
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="剝掉 pptx 裡嵌入的字型")
    ap.add_argument("files", nargs="+", help="要處理的 .pptx")
    ap.add_argument("--in-place", action="store_true",
                    help="直接覆寫原檔（預設是輸出 <原檔名>-nofonts.pptx）")
    args = ap.parse_args(argv)

    failed = False
    for src in args.files:
        if not src.lower().endswith(".pptx"):
            print(f"[skip] {src}：不是 .pptx")
            continue

        tmp = tempfile.NamedTemporaryFile(suffix=".pptx", delete=False).name
        try:
            before, after, n = strip(src, tmp)
            if problems := verify(tmp):
                print(f"[FAIL] {src}")
                for p in problems:
                    print(f"        {p}")
                print("        原檔未更動，也沒有產出檔案")
                failed = True
                continue

            dst = src if args.in_place else re.sub(
                r"\.pptx$", "-nofonts.pptx", src, flags=re.I
            )
            shutil.move(tmp, dst)
            tmp = None
            pct = (1 - after / before) * 100
            print(f"[ OK ] {src}")
            print(f"        剝掉 {n} 個字型檔：{before/1e6:.1f} MB → {after/1e6:.1f} MB"
                  f"（省 {pct:.0f}%）")
            if not args.in_place:
                print(f"        輸出：{dst}")
        finally:
            if tmp and os.path.exists(tmp):
                os.unlink(tmp)

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
