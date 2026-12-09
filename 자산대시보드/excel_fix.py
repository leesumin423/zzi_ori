"""미국포트폴리오 엑셀의 분기말 시트(미국주식_…)를 '그 시점 기준'으로 바로잡는다.

  - K열 종가      : 시트 기준일(분기말·연말) 마감 종가 (분할·병합 전 '그 당시 주식 수' 기준)
  - 배당(L)·빈도  : 기준일 직전 실제 지급 주당배당과 지급 주기(월/분기/반기/연), M·O 수식 참조 오류 수정
  - 분기말 환율   : 서울외국환중개 매매기준율(기준일, 휴일이면 직전 영업일)
  - J·W·Z 원화환산: 1400·1350 고정값 → 분기말 환율 칸 참조
  - Q~Z 분산종목  : 수량·금액 수식에 같은 종목의 모든 계좌 행이 들어가게 맞추고(빠진 종목은 줄 추가),
                    평가이익 = (그 종목 종가 − 평단) × 수량, 예상배당·연배당을 실제 배당·주기로

엑셀 파일은 XML 단위로만 고쳐서 차트·서식·다른 시트는 그대로 두고, 같은 비밀번호로 다시 잠근다.
고치기 전 원본은 output/백업/ 에 그대로(암호 걸린 채) 복사해 둔다.
"""
import datetime as dt
import io
import os
import re
import shutil
import zipfile

import openpyxl
from openpyxl.utils import get_column_letter, column_index_from_string

NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
RNS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
FREQ_TEXT = {12: "매월배당", 4: "분기배당", 2: "반기배당", 1: "연배당"}
DIV_TEXTS = set(FREQ_TEXT.values()) | {"없음"}


# ─────────────────────────── 시트 XML 직접 수정 ───────────────────────────

class SheetXML:
    def __init__(self, data, formulas):
        from lxml import etree
        self.et = etree
        self.root = etree.fromstring(data)
        self.data_el = self.root.find(f"{{{NS}}}sheetData")
        self.rows = {int(r.get("r")): r for r in self.data_el.findall(f"{{{NS}}}row")}
        self.formulas = formulas          # openpyxl(수식 모드) 시트: 공유수식 펼칠 때 사용
        self.unshared = set()

    def _cell(self, ref, create=True):
        m = re.match(r"([A-Z]+)(\d+)", ref)
        col, rn = column_index_from_string(m.group(1)), int(m.group(2))
        row = self.rows.get(rn)
        if row is None:
            if not create:
                return None
            row = self.et.Element(f"{{{NS}}}row", r=str(rn))
            after = [r for n, r in self.rows.items() if n < rn]
            if after:
                max(after, key=lambda e: int(e.get("r"))).addnext(row)
            else:
                self.data_el.insert(0, row)
            self.rows[rn] = row
        prev = None
        for c in row.findall(f"{{{NS}}}c"):
            cc = column_index_from_string(re.match(r"[A-Z]+", c.get("r")).group(0))
            if cc == col:
                return c
            if cc < col:
                prev = c
        if not create:
            return None
        c = self.et.Element(f"{{{NS}}}c", r=ref)
        # 서식은 바로 위 칸을 따른다
        above = self._cell(f"{m.group(1)}{rn - 1}", create=False) if rn > 1 else None
        if above is not None and above.get("s"):
            c.set("s", above.get("s"))
        if prev is not None:
            prev.addnext(c)
        else:
            row.insert(0, c)
        return c

    def _unshare(self, si):
        """공유수식 묶음(si)을 개별 수식으로 풀어 일부 칸만 바꿔도 깨지지 않게 한다."""
        if si in self.unshared:
            return
        self.unshared.add(si)
        for row in self.rows.values():
            for c in row.findall(f"{{{NS}}}c"):
                f = c.find(f"{{{NS}}}f")
                if f is not None and f.get("t") == "shared" and f.get("si") == si:
                    text = self.formulas[c.get("r")].value
                    if not (isinstance(text, str) and text.startswith("=")):
                        continue
                    for k in ("t", "si", "ref"):
                        f.attrib.pop(k, None)
                    f.text = text[1:]

    def _prepare(self, c):
        f = c.find(f"{{{NS}}}f")
        if f is not None and f.get("t") == "shared":
            self._unshare(f.get("si"))
        for tag in ("f", "v", "is"):
            for el in c.findall(f"{{{NS}}}{tag}"):
                c.remove(el)
        c.attrib.pop("t", None)

    def set_number(self, ref, value):
        c = self._cell(ref)
        self._prepare(c)
        v = self.et.SubElement(c, f"{{{NS}}}v")
        v.text = repr(float(value)) if not float(value).is_integer() else str(int(value))

    def set_formula(self, ref, formula, cached=None):
        c = self._cell(ref)
        self._prepare(c)
        f = self.et.SubElement(c, f"{{{NS}}}f")
        f.text = formula.lstrip("=")
        if cached is not None:
            v = self.et.SubElement(c, f"{{{NS}}}v")
            v.text = repr(float(cached))

    def set_text(self, ref, text):
        c = self._cell(ref)
        self._prepare(c)
        c.set("t", "inlineStr")
        is_ = self.et.SubElement(c, f"{{{NS}}}is")
        t = self.et.SubElement(is_, f"{{{NS}}}t")
        t.text = text

    def clear(self, ref):
        c = self._cell(ref, create=False)
        if c is not None:
            self._prepare(c)

    def tobytes(self):
        return self.et.tostring(self.root, xml_declaration=True, encoding="UTF-8", standalone=True)


def sheet_paths(z):
    from lxml import etree
    wb = etree.fromstring(z.read("xl/workbook.xml"))
    rels = etree.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    target = {r.get("Id"): r.get("Target") for r in rels}
    out = {}
    for s in wb.iter(f"{{{NS}}}sheet"):
        t = target.get(s.get(f"{{{RNS}}}id"), "")
        t = t.lstrip("/")
        out[s.get("name")] = t if t.startswith("xl/") else "xl/" + t
    return out


def finalize_package(z, replaced):
    """수정한 시트를 넣고 calcChain 제거 + 열 때 전체 재계산하도록 표시."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as w:
        for item in z.infolist():
            name = item.filename
            if name == "xl/calcChain.xml":
                continue
            data = replaced.get(name, z.read(name))
            if name == "[Content_Types].xml":
                data = re.sub(rb'<Override[^>]*PartName="/xl/calcChain.xml"[^>]*/>', b"", data)
            elif name == "xl/_rels/workbook.xml.rels":
                data = re.sub(rb'<Relationship[^>]*Target="[^"]*calcChain.xml"[^>]*/>', b"", data)
            elif name == "xl/workbook.xml":
                if b"<calcPr" in data:
                    data = re.sub(rb"<calcPr([^>]*?)\s*/>",
                                  lambda m: b"<calcPr" + re.sub(rb'\s*fullCalcOnLoad="[^"]*"', b"", m.group(1)) + b' fullCalcOnLoad="1"/>',
                                  data, count=1)
                else:
                    data = data.replace(b"</workbook>", b'<calcPr fullCalcOnLoad="1"/></workbook>')
            w.writestr(item, data)
        names = {i.filename for i in z.infolist()}
        for name, data in replaced.items():          # 새로 만든 시트 등
            if name not in names:
                w.writestr(name, data)
    return out.getvalue()


# ─────────────────────────── 무엇을 고칠지 계산 ───────────────────────────

def r2(x, nd=None):
    if x is None:
        return None
    nd = nd if nd is not None else (2 if abs(x) >= 10 else 4)
    return round(x, nd)


def freq_of(n):
    if n >= 10:
        return 12
    if n >= 3:
        return 4
    if n == 2:
        return 2
    return 1 if n == 1 else 0


def dividend_at(mkt, ticker, date):
    """기준일 직전 1회 지급액(그 당시 주식 수 기준)과 연 지급 횟수. 지급 이력 없으면 (None, 0)."""
    c = mkt.chart(ticker) if ticker else None
    if not c:
        return None, 0
    d = date.isoformat()
    start = (date - dt.timedelta(days=365)).isoformat()
    ev = [(x, a) for x, a in c.get("divs", []) if start < x <= d]
    if not ev:
        return None, 0
    last_day, amt = ev[-1]
    f = 1.0
    for sd, ratio in c.get("splits", []):         # 기준일 이후 분할 → 그 당시 주식 수 기준으로 되돌림
        if sd >= d and ratio > 0:                # 분할 당일 기록은 분할 전 수량으로 본다(종가와 동일 규칙)
            f *= ratio
    return amt * f, freq_of(len(ev))


def same_product(f, want):
    """'=L5*4*E5' 와 '=L5*E5*4' 처럼 곱하는 순서만 다른 수식은 같은 것으로 본다"""
    key = lambda x: sorted(str(x or "").lstrip("=").replace(" ", "").replace("$", "").upper().split("*"))
    return key(f) == key(want)


def close_enough(a, b, rel, absol):
    return abs(a - b) <= max(absol, rel * abs(b))


def num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def plan_sheet(ws, wv, date, mkt, tmap, alias, fx):
    """한 시트의 수정 목록 [(칸, 종류, 값, 캐시값, 설명)] 과 요약."""
    changes, notes = [], []
    hdr = next((r for r in range(1, 10) if any(ws.cell(r, c).value == "주식명" for c in range(1, 30))), None)
    if not hdr:
        return changes, ["표 머리글(주식명)을 찾지 못해 건너뜀"]
    col = {}
    for c in range(1, 40):
        v = ws.cell(hdr, c).value
        if isinstance(v, str):
            col.setdefault(v.strip(), c)
    price_c = next((c for c in range(1, 40) if isinstance(ws.cell(hdr, c).value, str) and "종가" in ws.cell(hdr, c).value), None)
    if not price_c:
        return changes, ["종가 열이 없는 옛 양식이라 건너뜀"]
    L = get_column_letter
    name_c, qty_c, avg_c = col["주식명"], col["주식수"], col["평단"]
    div_c, mul_c, note_c, yld_c = col.get("배당"), col.get("배당예상총액"), col.get("비고"), col.get("배당율")
    krw_c = col.get("원화환산")

    def add(ref, kind, val, cached=None, why=""):
        changes.append((ref, kind, val, cached, why))

    # 머리글·제목 날짜
    want = f"({date:%y.%m.%d} 종가)"
    hnums = [int(x) for x in re.findall(r"\d+", str(ws.cell(hdr, price_c).value))]
    if hnums[:3] != [date.year % 100, date.month, date.day]:
        add(f"{L(price_c)}{hdr}", "text", want, why="종가 기준일")
    t2 = ws.cell(2, 1).value
    want_title = f"({date:%y}. {date.month}. {date.day} 현재)"
    if isinstance(t2, str) and "현재" in t2:
        m = re.search(r"\((.*?)현재\)", t2)
        nums = [int(x) for x in re.findall(r"\d+", m.group(1))] if m else []
        if nums[:3] != [date.year % 100, date.month, date.day]:
            # 마지막 거래일이 기준일보다 앞선 경우(예: 24.3.28)는 그대로 둔다
            last_trade = None
            if len(nums) >= 3:
                try:
                    last_trade = dt.date(2000 + nums[0], nums[1], nums[2])
                except ValueError:
                    pass
            if not (last_trade and 0 <= (date - last_trade).days <= 4):
                add("A2", "text", want_title, why="제목 날짜(시트 이름 기준)")

    # 분기말 환율 칸
    fx_ref = None
    for r in range(hdr + 1, ws.max_row + 1):
        for c in range(1, 30):
            if ws.cell(r, c).value == "분기말 환율":
                fx_ref = (r, c + 1)
                break
        if fx_ref:
            break
    fx_abs = None
    if fx_ref and fx:
        fx_abs = f"${L(fx_ref[1])}${fx_ref[0]}"
        old = num(wv.cell(*fx_ref).value)
        if old is None or abs(old - fx) > 0.05:
            add(f"{L(fx_ref[1])}{fx_ref[0]}", "num", fx, why=f"분기말 환율 {old} → {fx} (서울외국환중개)")

    # 보유 행
    rows = []
    brk_c, broker = col.get("증권사"), None
    for r in range(hdr + 1, ws.max_row + 1):
        if any(ws.cell(r, c).value in ("합계", "매도") for c in range(1, 4)):
            break
        if brk_c and isinstance(ws.cell(r, brk_c).value, str) and ws.cell(r, brk_c).value.strip():
            broker = ws.cell(r, brk_c).value.strip()
        nm = ws.cell(r, name_c).value
        q, a = num(wv.cell(r, qty_c).value), num(wv.cell(r, avg_c).value)
        if isinstance(nm, str) and q is not None:
            rows.append(dict(r=r, name=nm.strip(), ticker=tmap.get(re.sub(r"\s+", " ", nm).strip().upper()), q=q, a=a or 0,
                             broker=broker or "?"))
    price_of, div_of = {}, {}
    for h in rows:
        r, t = h["r"], h["ticker"]
        if not t:
            notes.append(f"{h['name']}: 티커가 없어 종가를 비워 둠(상장폐지 등)")
            continue
        if t not in price_of:
            p = mkt.close_on(t, date)
            price_of[t] = r2(p) if p else None
            div_of[t] = dividend_at(mkt, t, date)
        p = price_of[t]
        if p is None:
            notes.append(f"{h['name']}({t}): {date} 종가를 찾지 못함")
            continue
        oldp = wv.cell(r, price_c).value
        fk = ws.cell(r, price_c).value
        mref = re.fullmatch(rf"={L(price_c)}(\d+)", str(fk).replace("$", "")) if isinstance(fk, str) else None
        if mref and any(x["r"] == int(mref.group(1)) and x["ticker"] == t for x in rows):
            pass                                   # 같은 종목 다른 계좌 행을 참조하는 수식은 그대로
        elif not (num(oldp) is not None and close_enough(oldp, p, 0.002, 0.011) and not isinstance(fk, str)):
            add(f"{L(price_c)}{r}", "num", p, why=f"{h['name']} 종가 {oldp} → {p}")
        if krw_c and fx_abs:
            fml = ws.cell(r, krw_c).value
            if isinstance(fml, str) and re.search(r"\*\s*1[34]\d0\b", fml):
                add(f"{L(krw_c)}{r}", "fml", re.sub(r"\*\s*1[34]\d0\b", "*" + fx_abs, fml), h["q"] * h["a"] * fx,
                    why=f"{h['name']} 원화환산 고정환율 → 분기말 환율")
        # 배당
        dps, fq = div_of[t]
        if div_c and mul_c:
            old_d = num(wv.cell(r, div_c).value)
            if dps and fq:
                d = r2(dps, 4)
                if old_d is None or not close_enough(old_d, d, 0.01, 0.0006):
                    add(f"{L(div_c)}{r}", "num", d, why=f"{h['name']} 1회 배당 {old_d} → {d} ({FREQ_TEXT[fq]})")
                want_m = f"={L(div_c)}{r}*{fq}*{L(qty_c)}{r}"
                if not same_product(ws.cell(r, mul_c).value, want_m):
                    add(f"{L(mul_c)}{r}", "fml", want_m, d * fq * h["q"], why=f"{h['name']} 배당예상총액 수식")
                if note_c and ws.cell(r, note_c).value in DIV_TEXTS | {None} and ws.cell(r, note_c).value != FREQ_TEXT[fq]:
                    add(f"{L(note_c)}{r}", "text", FREQ_TEXT[fq], why=f"{h['name']} 지급주기")
                if yld_c:
                    want_o = f"={L(mul_c)}{r}/G{r}" if col.get("투자금") == 7 else None
                    if want_o and str(ws.cell(r, yld_c).value).replace(" ", "") != want_o:
                        add(f"{L(yld_c)}{r}", "fml", want_o, (d * fq / h["a"]) if h["a"] else 0, why=f"{h['name']} 배당율 수식 참조")
            elif old_d:
                notes.append(f"{h['name']}({t}): 최근 1년 배당 기록이 없는데 배당 {old_d} 이 적혀 있음 (확인 필요)")
            # 배당 없는 종목인데 배당율 수식이 다른 행을 가리키는 경우
            if yld_c and not (dps and fq):
                fo = ws.cell(r, yld_c).value
                if isinstance(fo, str) and fo.startswith("=") and fo.replace(" ", "") != f"={L(mul_c)}{r}/G{r}":
                    add(f"{L(yld_c)}{r}", "fml", f"={L(mul_c)}{r}/G{r}", 0, why=f"{h['name']} 배당율 수식 참조")

    # Q~Z 분산종목
    sp = col.get("분산종목")
    if sp:
        cq, cs, ct, cu = sp + 1, sp + 2, sp + 3, sp + 4
        cw, cx, cy, cz = sp + 6, sp + 7, sp + 8, sp + 9
        heads = [ws.cell(hdr, c).value for c in (cq, cs, ct, cu, cw, cx, cy, cz)]
        has = lambda c: ws.cell(hdr, c).value not in (None, "")   # 머리글이 있는 칸만 고친다
        by_ticker = {}
        for h in rows:
            if h["ticker"]:
                by_ticker.setdefault(h["ticker"], []).append(h)
        cv = sp + 5
        seen, last_sp = set(), None
        for r in range(hdr + 1, ws.max_row + 1):
            nm = ws.cell(r, sp).value
            if not isinstance(nm, str) or not nm.strip():
                continue
            key = re.sub(r"\s+", " ", nm).strip().upper()
            t = tmap.get(key) or alias.get(nm.strip()) or alias.get(key) or key
            seen.add(t)
            last_sp = r
            mine = by_ticker.get(t, [])
            if not mine:
                notes.append(f"분산종목 '{nm}': 보유 목록에서 같은 종목을 찾지 못함")
                continue
            mine_rows = {h["r"] for h in mine}

            def fix_sum(c, letter, valfn):
                f = ws.cell(r, c).value
                if not (isinstance(f, str) and f.startswith("=")):
                    return num(wv.cell(r, c).value)
                terms = f[1:].replace(" ", "").split("+")
                refs = [int(x[1:]) for x in terms if re.fullmatch(letter + r"\d+", x)]
                consts = [float(x) for x in terms if re.fullmatch(r"\d+(\.\d+)?", x)]
                if len(refs) + len(consts) != len(terms):
                    return num(wv.cell(r, c).value)     # 덧셈만 있는 수식이 아니면 손대지 않음
                val = sum(valfn(h) for h in mine) + sum(consts)
                if set(refs) != mine_rows:
                    new = "=" + "+".join([f"{letter}{x}" for x in sorted(mine_rows)] + [x for x in terms if not x.startswith(letter)])
                    add(f"{L(c)}{r}", "fml", new, val, why=f"분산 '{nm}' {heads[0] if c == cq else heads[1]} 수식을 같은 종목 행으로 맞춤 → {new}")
                return val

            qty = fix_sum(cq, "E", lambda h: h["q"])
            cost = fix_sum(cs, "G", lambda h: h["q"] * h["a"])
            # 수량 확인 내역 + 비고(계좌) 보완
            listed = sum(h["q"] for h in mine)
            parts = " + ".join(f"{h['broker']} {h['q']:g}" for h in mine)
            extra = (qty or 0) - listed
            notes.append(f"분산 '{nm}' 수량 확인: {qty:g}주 = {parts}" + (f" + 목록 밖 계좌 {extra:g}" if abs(extra) > 1e-6 else "")
                         if qty is not None else f"분산 '{nm}': 수량을 읽지 못함")
            if has(cv):
                v = str(ws.cell(r, cv).value or "")
                have = {x.strip() for x in re.split(r"[,.\s]+", v) if x.strip()}
                miss = [b for b in dict.fromkeys(h["broker"] for h in mine) if b not in have and b != "?"]
                if miss:
                    notes.append(f"분산 '{nm}': 보유 목록상 계좌 {', '.join(miss)} 가 비고({v.strip() or '빈칸'})에 없음 — 확인 필요")
            avg = cost / qty if qty and cost is not None else None
            p = price_of.get(t)
            prow = min(mine_rows)
            if p is not None and qty and has(cu):
                want_u = f"=({L(price_c)}{prow}-{L(ct)}{r})*{L(cq)}{r}"
                if str(ws.cell(r, cu).value).replace(" ", "") != want_u:
                    add(f"{L(cu)}{r}", "fml", want_u, (p - avg) * qty,
                        why=f"분산 '{nm}' 평가이익: (종가−평단)×수량, {L(price_c)}{prow} 참조")
            if fx_abs and qty and has(cw):
                fw = ws.cell(r, cw).value
                if isinstance(fw, str) and re.search(r"\b1[34]\d0\b", fw):
                    add(f"{L(cw)}{r}", "fml", f"={L(ct)}{r}*{L(cq)}{r}*{fx_abs}", cost * fx, why=f"분산 '{nm}' 원화환산 → 분기말 환율")
            dps, fq = div_of.get(t, (None, 0))
            if qty and dps and fq and has(cx) and has(cy):
                d = r2(dps, 4)
                old_x = num(wv.cell(r, cx).value)
                if old_x is None or not close_enough(old_x, d, 0.01, 0.0006):
                    add(f"{L(cx)}{r}", "num", d, why=f"분산 '{nm}' 예상배당 {old_x} → {d}")
                want_y = f"={L(cx)}{r}*{L(cq)}{r}*{fq}"
                if not same_product(ws.cell(r, cy).value, want_y):
                    add(f"{L(cy)}{r}", "fml", want_y, d * qty * fq, why=f"분산 '{nm}' 연 배당($) ×{fq}")
                if fx_abs and has(cz):
                    want_z = f"={L(cy)}{r}*{fx_abs}"
                    if str(ws.cell(r, cz).value).replace(" ", "") != want_z:
                        add(f"{L(cz)}{r}", "fml", want_z, d * qty * fq * fx, why=f"분산 '{nm}' 연배당(원) → 분기말 환율")

        # 두 줄 이상(여러 계좌)으로 나눠 가진 종목인데 분산종목 표에 없으면 새 줄로 추가
        missing = [t for t, hs in by_ticker.items() if len(hs) > 1 and t not in seen]
        if missing and last_sp:
            first_sp = next(r for r in range(hdr + 1, last_sp + 1) if isinstance(ws.cell(r, sp).value, str) and ws.cell(r, sp).value.strip())
            sum_row = next((r for r in range(last_sp + 1, last_sp + 4)
                            if any(isinstance(ws.cell(r, c).value, str) and "SUM(" in ws.cell(r, c).value.upper() for c in range(cq, cz + 1))), None)
            new_last = last_sp + len(missing)
            span = range(sp, cz + 1)
            if sum_row is not None:
                new_sum = max(sum_row, new_last + 1)
                blocked = any(ws.cell(rr, c).value not in (None, "") for rr in range(sum_row + 1, new_sum + 1) for c in span)
            else:
                new_sum = None
                blocked = False
            blocked = blocked or any(ws.cell(rr, c).value not in (None, "") for rr in range(last_sp + 1, new_last + 1)
                                     for c in span if rr != sum_row)
            if blocked:
                notes.append("분산종목 표에 없는 여러 계좌 종목: " + ", ".join(by_ticker[t][0]["name"] for t in missing)
                             + " — 표 아래 칸이 차 있어 자동 추가하지 못함(직접 추가 필요)")
            else:
                if sum_row is not None:
                    for c in span:
                        f = ws.cell(sum_row, c).value
                        if isinstance(f, str) and "SUM(" in f.upper():
                            nf = re.sub(r"SUM\(([A-Z]+)\d+:([A-Z]+)\d+\)", lambda m: f"SUM({m.group(1)}{first_sp}:{m.group(2)}{new_last})", f, flags=re.I)
                            if new_sum != sum_row:
                                add(f"{L(c)}{new_sum}", "fml", nf, why=f"분산종목 합계 줄을 {new_sum}행으로 내리고 범위 확장")
                                if sum_row > new_last:
                                    add(f"{L(c)}{sum_row}", "clear", None)
                            elif nf != f:
                                add(f"{L(c)}{sum_row}", "fml", nf, why="분산종목 합계 범위 확장")
                for i, t in enumerate(missing):
                    r = last_sp + 1 + i
                    hs = by_ticker[t]
                    q = sum(h["q"] for h in hs); cost = sum(h["q"] * h["a"] for h in hs)
                    p = price_of.get(t); dps, fq = div_of.get(t, (None, 0))
                    nm = hs[0]["name"]
                    add(f"{L(sp)}{r}", "text", nm, why=f"분산종목에 '{nm}' 추가 ({' + '.join(h['broker'] + ' ' + format(h['q'], 'g') for h in hs)})")
                    add(f"{L(cq)}{r}", "fml", "=" + "+".join(f"E{h['r']}" for h in hs), q)
                    add(f"{L(cs)}{r}", "fml", "=" + "+".join(f"G{h['r']}" for h in hs), cost)
                    add(f"{L(ct)}{r}", "fml", f"={L(cs)}{r}/{L(cq)}{r}", cost / q if q else 0)
                    if p is not None and has(cu):
                        add(f"{L(cu)}{r}", "fml", f"=({L(price_c)}{hs[0]['r']}-{L(ct)}{r})*{L(cq)}{r}", (p - cost / q) * q if q else 0)
                    if has(cv):
                        add(f"{L(cv)}{r}", "text", ", ".join(dict.fromkeys(h["broker"] for h in hs)))
                    if fx_abs and has(cw):
                        add(f"{L(cw)}{r}", "fml", f"={L(ct)}{r}*{L(cq)}{r}*{fx_abs}", cost * fx)
                    if dps and fq and has(cx) and has(cy):
                        d = r2(dps, 4)
                        add(f"{L(cx)}{r}", "num", d)
                        add(f"{L(cy)}{r}", "fml", f"={L(cx)}{r}*{L(cq)}{r}*{fq}", d * q * fq)
                        if fx_abs and has(cz):
                            add(f"{L(cz)}{r}", "fml", f"={L(cy)}{r}*{fx_abs}", d * q * fq * fx)
    # 매도 칸 원화환산도 고정 환율 대신 분기말 환율로
    if fx_abs:
        sh = next((r for r in range(hdr + 1, ws.max_row + 1) if ws.cell(r, name_c).value == "주식명"), None)
        kc = next((c for c in range(1, 30) if sh and str(ws.cell(sh, c).value or "").strip() == "원화환산"), None)
        if sh and kc:
            for r in range(sh + 1, _section(ws, sh + 1)):
                fml = ws.cell(r, kc).value
                if isinstance(fml, str) and re.fullmatch(r"=\s*[A-Z]+\d+\s*\*\s*1[34]\d0", fml):
                    pv = num(wv.cell(r, kc).value)
                    add(f"{L(kc)}{r}", "fml", re.sub(r"1[34]\d0$", fx_abs, fml), pv / 1400 * fx if pv is not None and "1400" in fml else None,
                        why=f"매도 {ws.cell(r, name_c).value} 원화환산 고정환율 → 분기말 환율" if ws.cell(r, name_c).value else "")
    return changes, notes


# ─────────────────────────── 실행 ───────────────────────────

def apply_changes(sx, changes):
    for ref, kind, val, cached, _ in changes:
        if kind == "num":
            sx.set_number(ref, val)
        elif kind == "fml":
            sx.set_formula(ref, val, cached)
        elif kind == "clear":
            sx.clear(ref)
        else:
            sx.set_text(ref, val)


def save_package(path, raw, z, replaced, enc, get_password, out_dir, tag="보정전"):
    """수정본을 같은 비밀번호로 잠가 원래 자리에 저장. 원본은 out_dir/백업. 반환: 백업 경로"""
    new_plain = finalize_package(z, replaced)
    openpyxl.load_workbook(io.BytesIO(new_plain))          # 깨지지 않았는지 다시 열어 확인
    if enc:
        from msoffcrypto.format.ooxml import OOXMLFile
        pw = get_password() if get_password else None
        if not pw:
            raise RuntimeError("비밀번호를 확인할 수 없어 저장하지 않았습니다.")
        buf = io.BytesIO()
        OOXMLFile(io.BytesIO(new_plain)).encrypt(pw, buf)
        del pw
        new_raw = buf.getvalue()
    else:
        new_raw = new_plain
    bdir = os.path.join(out_dir, "백업")
    os.makedirs(bdir, exist_ok=True)
    stem, ext = os.path.splitext(os.path.basename(path))
    backup = os.path.join(bdir, f"{stem}_{tag}_{dt.datetime.now():%Y%m%d-%H%M%S}{ext}")
    with open(backup, "wb") as f:
        f.write(raw)
    old = sorted((f for f in os.listdir(bdir) if f.startswith(stem + "_")), reverse=True)
    for f in old[30:]:                                     # 백업은 최근 30개만 남김
        try:
            os.remove(os.path.join(bdir, f))
        except OSError:
            pass
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(new_raw)
    try:
        os.replace(tmp, path)
    except PermissionError:
        os.remove(tmp)
        raise
    return backup


def month_cols(ws, max_row=12):
    """'1월'~'12월' 머리글 → {월: 열번호}, 머리글 행"""
    for r in range(1, max_row + 1):
        cols = {}
        for c in range(1, 30):
            v = ws.cell(r, c).value
            m = re.fullmatch(r"\s*(\d{1,2})\s*월\s*", str(v or ""))
            if m and 1 <= int(m.group(1)) <= 12 and int(m.group(1)) not in cols:
                cols[int(m.group(1))] = c
        if len(cols) >= 6:
            return cols, r
    return {}, None


def month_end(y, m):
    return dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)


def plan_div_fx(ws, wv, year, mkt, today):
    """배당시트 '월말 환율' 줄을 서울외국환중개 월말 매매기준율로"""
    changes, notes = [], []
    cols, _ = month_cols(ws)
    fx_row = next((r for r in range(1, ws.max_row + 1) for c in range(1, 7)
                   if str(ws.cell(r, c).value or "").replace(" ", "") == "월말환율"), None)
    if not cols or not fx_row:
        return changes, ["'월말 환율' 줄이나 월 머리글을 찾지 못해 건너뜀"]
    for m, c in sorted(cols.items()):
        d = month_end(year, m)
        if d >= today:
            continue
        fx, fd = mkt.fx(d)
        if not fx:
            notes.append(f"{m}월말 환율을 받지 못함")
            continue
        old = num(wv.cell(fx_row, c).value)
        if old is None or abs(old - fx) > 0.05:
            changes.append((f"{get_column_letter(c)}{fx_row}", "num", fx, None, f"{m}월말 환율 {old} → {fx} ({fd}, 서울외국환중개)"))
    return changes, notes


def plan_kr_closes(ws, wv, mkt, resolve, today):
    """전체주식현황_YY년말: 'NN년 종가' 열을 그해 마지막 거래일 종가로"""
    changes, notes = [], []
    hdr = next((r for r in range(1, 6) if any(str(ws.cell(r, c).value or "").strip() == "주식명" for c in range(1, 12))), None)
    if not hdr:
        return changes, ["머리글(주식명)을 찾지 못해 건너뜀"]
    name_c = next(c for c in range(1, 12) if str(ws.cell(hdr, c).value or "").strip() == "주식명")
    ycols = []
    for c in range(1, 20):
        m = re.fullmatch(r"\s*(\d{2})\s*년\s*종가\s*", str(ws.cell(hdr, c).value or ""))
        if m:
            d = dt.date(2000 + int(m.group(1)), 12, 31)
            if d < today:
                ycols.append((c, d))
    if not ycols:
        return changes, ["'NN년 종가' 열이 없어 건너뜀"]
    for r in range(hdr + 1, ws.max_row + 1):
        nm = ws.cell(r, name_c).value
        if not isinstance(nm, str) or not nm.strip():
            continue
        code = resolve(nm.strip())
        if not code:
            notes.append(f"{nm.strip()}: 종목코드를 찾지 못해 건너뜀")
            continue
        for c, d in ycols:
            p = mkt.kr_close(code, d) if hasattr(mkt, "kr_close") else None
            if p is None:
                p = mkt.close_on(code, d)
            if p is None:
                continue
            p = round(p)
            old = num(wv.cell(r, c).value)
            if old is None or abs(old - p) > max(1, 0.002 * p):
                changes.append((f"{get_column_letter(c)}{r}", "num", p, None,
                                f"{nm.strip()}({code}) {d.year}년 종가 {old} → {p:,}"))
    return changes, notes


def fix_plan(plain, mkt, tmap, alias, sheet_date, log=print, resolve_kr=None, today=None, txs_all=None, kr_cands=None,
             held=None):
    """복호화된 엑셀 바이트에서 고칠 곳을 찾는다. 반환: (zip, 바뀐 시트 파트, 시트별 보고, 값 통합문서, 자동 기록한 배당)"""
    wbf = openpyxl.load_workbook(io.BytesIO(plain))
    wbv = openpyxl.load_workbook(io.BytesIO(plain), data_only=True)
    z = zipfile.ZipFile(io.BytesIO(plain))
    paths = sheet_paths(z)
    replaced, report, filled = {}, [], []
    today = today or dt.date.today()
    for ws in wbf.worksheets:
        title = ws.title
        fx = None
        if title.startswith("미국주식_"):
            date = sheet_date(title)
            if not date or date >= today:
                continue
            fx, _ = mkt.fx(date)
            log(f"  {title} ({date}) 확인 중…")
            changes, notes = plan_sheet(ws, wbv[title], date, mkt, tmap, alias, fx)
        elif re.fullmatch(r"배당시트\((\d{2})\)", title):
            year = 2000 + int(re.fullmatch(r"배당시트\((\d{2})\)", title).group(1))
            date = dt.date(year, 12, 31)
            log(f"  {title} 월말 환율·합계 수식·배당 확인 중…")
            changes, notes = plan_div_fx(ws, wbv[title], year, mkt, today)
            c2, n2 = plan_div_totals(ws, year)
            pt = f"배당시트({(year - 1) % 100:02d})"
            prev = (wbf[pt], wbv[pt]) if pt in wbf.sheetnames else None
            c3, n3, f3 = plan_div_auto(ws, wbv[title], year, mkt, today, tmap, alias or {}, kr_cands, txs_all, prev, held)
            changes, notes = changes + c2 + c3, notes + n2 + n3
            for x in f3:
                x["sheet"] = title
            filled += f3
        elif re.fullmatch(r"전체주식현황_(\d{2})년\s*말", title) and resolve_kr:
            date = dt.date(2000 + int(re.search(r"(\d{2})", title).group(1)), 12, 31)
            log(f"  {title} 연말 종가 확인 중…")
            changes, notes = plan_kr_closes(ws, wbv[title], mkt, resolve_kr, today)
        else:
            continue
        report.append(dict(sheet=title, date=date.isoformat(), fx=fx, changes=[dict(cell=c[0], why=c[4]) for c in changes if c[4]], notes=notes))
        if not changes:
            continue
        sx = SheetXML(z.read(paths[title]), ws)
        apply_changes(sx, changes)
        replaced[paths[title]] = sx.tobytes()
    return z, replaced, report, wbv, filled


def fix_portfolio(path, mkt, tmap, alias, decrypt, sheet_date, out_dir, save=True, log=print, get_password=None,
                  resolve_kr=None, txs=None, today=None, txs_all=None, kr_cands=None, held=None):
    """path 엑셀을 고쳐 같은 자리에 저장(원본은 out_dir/백업). 반환: 보고서 dict
    txs([(번호, 매수·매도 기록)])를 주면 끝난 분기의 시트가 없을 때 새로 만들고 그 기록을 반영한다."""
    raw, plain, enc = decrypt(path)
    today = today or dt.date.today()
    created = []
    if txs is not None:
        plain, created = add_quarter_sheets(plain, txs, sheet_date, tmap, alias, today, log)
        plain, made = add_year_div_sheet(plain, today, log)
        created += made
    z, replaced, report, wbv, filled = fix_plan(plain, mkt, tmap, alias, sheet_date, log, resolve_kr, today, txs_all, kr_cands, held)
    total = sum(len(s["changes"]) for s in report)
    result = dict(file=os.path.basename(path), total=total, sheets=report, saved=False, created=created, divFilled=filled,
                  dividends=dividend_changes(wbv, mkt, tmap, sheet_date, today))
    if not (replaced or created) or not save:
        return result
    result.update(saved=True, backup=save_package(path, raw, z, replaced, enc, get_password, out_dir))
    return result


# ─────────────────────────── 끝난 분기 시트 자동 생성 ───────────────────────────

def quarter_ends(after, today):
    """after 다음부터 오늘 전까지 끝난 분기말 날짜들"""
    out, y = [], after.year
    while True:
        for m in (3, 6, 9, 12):
            d = month_end(y, m)
            if d >= today:
                return out
            if d > after:
                out.append(d)
        y += 1


def quarter_title(d, like):
    """기존 시트 이름 모양을 따라: '미국주식_26년 3분기말' / 4분기는 '미국주식_26년말'"""
    sp = " " if re.search(r"\d{2}년 \d분기", like or "") or not like else ""
    if d.month == 12:
        return f"미국주식_{d:%y}년말"
    return f"미국주식_{d:%y}년{sp}{d.month // 3}분기말"


def _section(ws, start, stop_words=("합계",)):
    for r in range(start, ws.max_row + 1):
        if any(ws.cell(r, c).value in stop_words for c in range(1, 4)):
            return r
    return ws.max_row + 1


_REF = re.compile(r"(?<![A-Za-z0-9_.'\"])(!)?(\$?)([A-Z]{1,3})(\$?)(\d+)(?::(\$?)([A-Z]{1,3})(\$?)(\d+))?(?![A-Za-z0-9_(])")


def shift_refs(text, new, grow, first):
    """수식·범위 글자에서 행 번호를 new(행)으로 옮긴다. 다른 시트 참조('시트'!A1)와 "글자"는 그대로.
    grow(끝행) → 바로 아래에 줄이 끼면 늘릴 줄 수: first 행 이상에서 시작하는 범위만 늘림(합계 SUM 등)."""
    out, i = [], 0
    for part in re.split(r'("[^"]*")', text):
        if part.startswith('"'):
            out.append(part)
            continue

        def rep(m):
            if m.group(1):
                return m.group(0)
            a = f"{m.group(2)}{m.group(3)}{m.group(4)}{new(int(m.group(5)))}"
            if m.group(7) is None:
                return a
            s, e = int(m.group(5)), int(m.group(9))
            ne = new(e) + (grow(e) if first <= s <= e else 0)
            return f"{a}:{m.group(6)}{m.group(7)}{m.group(8)}{ne}"
        out.append(_REF.sub(rep, part))
    return "".join(out)


def insert_rows(sx, inserts, first, last_col, no_grow=None):
    """sx 시트에 줄을 끼워 넣는다. inserts: {원래 행 a: [새 줄 값 dict…]} (a 행 앞에 들어감, 서식·수식은 a-1 행을 따름).
    no_grow: {a: {열 글자: 늘릴 줄 수}} — a 에 끼운 줄 바로 위에서 끝나는 병합칸 중 이 열에서 시작하는 것은
             그 수만큼만 늘림(새 계좌 줄은 계좌 병합에, 섹터 병합엔 넣지 않음)
    반환: {(a, k): 새 행 번호}"""
    from openpyxl.formula.translate import Translator
    E = sx.et
    for row in list(sx.rows.values()):                        # 공유수식은 미리 풀어 둔다
        for c in row.findall(f"{{{NS}}}c"):
            f = c.find(f"{{{NS}}}f")
            if f is not None and f.get("t") == "shared":
                sx._unshare(f.get("si"))
    cnt = {a: len(v) for a, v in inserts.items() if v}
    new = lambda r: r + sum(n for a, n in cnt.items() if a <= r)
    grow = lambda e: cnt.get(e + 1, 0)
    sh = lambda t: shift_refs(t, new, grow, first)
    for row in sorted(sx.rows.values(), key=lambda e: -int(e.get("r"))):
        rn = int(row.get("r"))
        row.set("r", str(new(rn)))
        for c in row.findall(f"{{{NS}}}c"):
            col = re.match(r"[A-Z]+", c.get("r")).group(0)
            c.set("r", f"{col}{new(rn)}")
            f = c.find(f"{{{NS}}}f")
            if f is not None and f.text:
                f.text = sh(f.text)
    no_grow = no_grow or {}
    for el in sx.root.iter():
        if el is sx.data_el or el.tag == f"{{{NS}}}c" or el.tag == f"{{{NS}}}row":
            continue
        for at in ("ref", "sqref"):
            if el.get(at) and el.tag != f"{{{NS}}}f":
                vals = []
                for x in el.get(at).split():
                    g = grow
                    if el.tag == f"{{{NS}}}mergeCell":
                        c0 = re.match(r"\$?([A-Z]+)", x).group(1)
                        g = lambda e, c0=c0: no_grow.get(e + 1, {}).get(c0, grow(e))
                    vals.append(shift_refs(x, new, g, first))
                el.set(at, " ".join(vals))
        if el.tag in (f"{{{NS}}}formula", f"{{{NS}}}formula1", f"{{{NS}}}formula2") and el.text:
            el.text = sh(el.text)
    sx.rows = {int(r.get("r")): r for r in sx.data_el.findall(f"{{{NS}}}row")}
    placed = {}
    for a in sorted(cnt):
        tpl_r = new(a - 1)
        tpl = sx.rows.get(tpl_r)
        prev = tpl
        for k, vals in enumerate(inserts[a]):
            rn = new(a - 1) + 1 + k
            row = E.Element(f"{{{NS}}}row", r=str(rn))
            for at in ("s", "customFormat", "ht", "customHeight"):
                if tpl is not None and tpl.get(at):
                    row.set(at, tpl.get(at))
            for c in (tpl.findall(f"{{{NS}}}c") if tpl is not None else []):
                col = re.match(r"[A-Z]+", c.get("r")).group(0)
                if column_index_from_string(col) > last_col:
                    continue
                nc = E.SubElement(row, f"{{{NS}}}c", r=f"{col}{rn}")
                if c.get("s"):
                    nc.set("s", c.get("s"))
                f = c.find(f"{{{NS}}}f")
                if f is not None and f.text and col not in vals:
                    E.SubElement(nc, f"{{{NS}}}f").text = Translator("=" + f.text, origin=f"{col}{tpl_r}").translate_formula(f"{col}{rn}")[1:]
            (prev if prev is not None else sx.data_el[-1]).addnext(row)
            prev = row
            sx.rows[rn] = row
            for col, v in vals.items():
                if v is None:
                    continue
                if isinstance(v, str):
                    sx.set_text(f"{col}{rn}", v)
                else:
                    sx.set_number(f"{col}{rn}", v)
            placed[(a, k)] = rn
    return placed


def build_quarter_sheet(z, wbf, wbv, paths, src_title, new_title, date, txs, tmap, alias):
    """src 시트를 복사해 date 기준 새 분기 시트를 만들고, (src 기준일, date] 사이 매수·매도를 반영.
    반환: (파트 dict, 반영한 기록 번호들, 참고 메모들)"""
    ws, wv = wbf[src_title], wbv[src_title]
    sx = SheetXML(z.read(paths[src_title]), ws)
    notes, used = [], []
    hdr = next((r for r in range(1, 10) if any(ws.cell(r, c).value == "주식명" for c in range(1, 30))), None)
    if not hdr:
        raise ValueError(f"{src_title}: 표 머리글(주식명)을 찾지 못함")
    col = {}
    for c in range(1, 30):
        v = ws.cell(hdr, c).value
        if isinstance(v, str):
            col.setdefault(v.strip(), c)
    L = get_column_letter
    name_c, qty_c, avg_c, brk_c = col["주식명"], col["주식수"], col["평단"], col.get("증권사")
    end = _section(ws, hdr + 1, ("합계", "매도"))
    rows, broker = [], None
    for r in range(hdr + 1, end):
        if brk_c and isinstance(ws.cell(r, brk_c).value, str) and ws.cell(r, brk_c).value.strip():
            broker = ws.cell(r, brk_c).value.strip()
        nm = ws.cell(r, name_c).value
        q = num(wv.cell(r, qty_c).value)
        if isinstance(nm, str) and nm.strip() and q is not None:
            key = re.sub(r"\s+", " ", nm).strip().upper()
            rows.append(dict(r=r, name=nm.strip(), ticker=tmap.get(key) or (alias.get(nm.strip()) or "").upper() or None,
                             broker=broker or "", q=q, a=num(wv.cell(r, avg_c).value) or 0, touched=False))

    def find(t):
        tk = (t.get("ticker") or "").upper() or tmap.get(re.sub(r"\s+", " ", t.get("name") or "").strip().upper())
        same = [h for h in rows if (tk and h["ticker"] == tk) or (not tk and _key(h["name"]) == _key(t.get("name")))]
        kb = _key(t.get("broker"))
        by = [h for h in same if kb and (kb in _key(h["broker"]) or _key(h["broker"]) in kb)]
        return tk, same, by

    sells = []
    for i, t in sorted(txs, key=lambda x: x[1]["date"]):
        q, p = float(t.get("qty") or 0), float(t.get("price") or 0)
        label = f"{t['date']} {'매수' if t['type'] == 'buy' else '매도'} {t.get('name') or t.get('ticker')} {q:g}주"
        tk, same, by = find(t)
        if q <= 0:
            continue
        if t["type"] == "buy":
            if not by and len(same) == 1 and not t.get("broker"):
                by = same
            if not by:
                if not tk:
                    notes.append(f"{label}: 종목(티커)을 알 수 없어 엑셀엔 못 넣음(대시보드에는 반영됨)")
                    continue
                nm = (t.get("name") or tk).strip()
                br = (t.get("broker") or (same[0]["broker"] if same else "") or "").strip()
                grp = [x for x in rows if x["r"] and _key(x["broker"]) == _key(br)]
                if same and not t.get("name"):
                    nm = same[0]["name"]                           # 다른 계좌에 같은 종목이 있으면 그 이름으로
                h = dict(r=None, at=(max(x["r"] for x in grp) + 1) if grp else end, newgrp=not grp, name=nm, ticker=tk,
                         broker=br, q=0.0, a=0.0, touched=True)
                rows.append(h)
                tmap.setdefault(re.sub(r"\s+", " ", nm).strip().upper(), tk)
                notes.append(f"{label}: 새 종목이라 {br or '맨 아래'} 줄 아래에 한 줄 추가")
                by = [h]
            h = by[0]
            cost = h["q"] * h["a"] + q * p
            h["q"] += q; h["a"] = cost / h["q"]; h["touched"] = True
        else:
            if not by:
                by = [h for h in same if h["q"] > 1e-9]
            if not by:
                notes.append(f"{label}: 보유 줄을 찾지 못해 엑셀엔 못 넣음(대시보드에는 반영됨)")
                continue
            h = by[0]
            qq = min(q, h["q"])
            if qq < q:
                notes.append(f"{label}: 보유 {h['q']:g}주보다 많아 {qq:g}주만 반영")
            sells.append(dict(broker=h["broker"], name=h["name"], q=qq, buy=h["a"], sell=p))
            h["q"] -= qq; h["touched"] = True
            if h["q"] <= 1e-9:
                notes.append(f"{h['name']}({h['broker']}) 전량 매도 → 0주로 남겨 둠(줄은 직접 지워도 됨)")
        used.append(i)
    for h in rows:
        if h["touched"] and h["r"]:
            sx.set_number(f"{L(qty_c)}{h['r']}", round(h["q"], 6))
            sx.set_number(f"{L(avg_c)}{h['r']}", round(h["a"], 4))

    # 매도 칸: 이번 분기 매도만 남긴다
    sh = next((r for r in range(end, ws.max_row + 1) if ws.cell(r, name_c).value == "주식명"), None)
    if sh:
        scol = {}
        for c in range(1, 30):
            v = ws.cell(sh, c).value
            if isinstance(v, str):
                scol.setdefault(v.strip(), c)
        s_end = _section(ws, sh + 1)
        data_rows = list(range(sh + 1, s_end))
        keep = {scol.get(k) for k in ("총 수익", "원화환산")} - {None}
        label_c = 1
        for r in data_rows:
            for c in range(2, 12):
                v = ws.cell(r, c).value
                if c in keep or v is None or c == label_c:
                    continue
                if isinstance(v, str) and v.startswith("="):
                    continue
                sx.clear(f"{L(c)}{r}")
        bq, bb, bs = scol.get("주식수"), scol.get("매수가격"), scol.get("매도가격")
        pc, kc = scol.get("총 수익"), scol.get("원화환산")
        mul = None
        for r in data_rows:
            f = ws.cell(r, kc).value if kc else None
            if isinstance(f, str) and f.startswith("="):
                mul = re.sub(r"^=\s*[A-Z]+\d+", "", f)
                break
        if len(sells) > len(data_rows):
            notes.append(f"매도 {len(sells)}건 중 {len(data_rows)}건만 매도 칸에 들어감(칸 부족) — 나머지는 줄을 늘려 직접 입력")
        last_b = None
        for r, x in zip(data_rows, sells):
            if brk_c and scol.get("증권사") and x["broker"] != last_b:
                sx.set_text(f"{L(scol['증권사'])}{r}", x["broker"]); last_b = x["broker"]
            sx.set_text(f"{L(name_c)}{r}", x["name"])
            if bq: sx.set_number(f"{L(bq)}{r}", round(x["q"], 6))
            if bb: sx.set_number(f"{L(bb)}{r}", round(x["buy"], 4))
            if bs: sx.set_number(f"{L(bs)}{r}", round(x["sell"], 4))
            if pc and bq and bb and bs:
                f = ws.cell(r, pc).value
                if not (isinstance(f, str) and f.startswith("=")):
                    sx.set_formula(f"{L(pc)}{r}", f"{L(bq)}{r}*({L(bs)}{r}-{L(bb)}{r})", x["q"] * (x["sell"] - x["buy"]))
            if kc and pc and mul is not None:
                f = ws.cell(r, kc).value
                if not (isinstance(f, str) and f.startswith("=")):
                    sx.set_formula(f"{L(kc)}{r}", f"{L(pc)}{r}{mul}")
    # 새 종목 줄 끼워 넣기 (새로 만든 시트라 다른 시트에서 이 시트를 가리키는 수식이 없어 안전)
    added = [h for h in rows if h["r"] is None and h["q"] > 1e-9]
    if added:
        last_col = 1
        while last_col < 40 and ws.cell(hdr, last_col + 1).value not in (None, ""):
            last_col += 1
        price_c = next((c for c in range(1, last_col + 1) if "종가" in str(ws.cell(hdr, c).value or "")), None)
        ins, keep = {}, {}
        added.sort(key=lambda h: (h["at"], h["newgrp"]))      # 같은 자리면 기존 계좌 줄을 먼저, 새 계좌 줄은 뒤에
        for h in added:
            k = keep.setdefault(h["at"], {})
            if name_c > 1:
                k[L(name_c - 1)] = 0                              # 섹터 병합은 늘리지 않음
            if brk_c:
                k[L(brk_c)] = k.get(L(brk_c), 0) + (0 if h["newgrp"] else 1)
            vals = {L(name_c): h["name"], L(qty_c): round(h["q"], 6), L(avg_c): round(h["a"], 4)}
            if brk_c:
                vals[L(brk_c)] = h["broker"] if h["newgrp"] and h["broker"] else None
            if price_c:
                vals[L(price_c)] = None                       # 종가는 이어지는 보정이 채움
            for c in range(1, last_col + 1):                  # 섹터·메모 등 글자 칸은 비움
                vals.setdefault(L(c), None)
            for c in range(1, last_col + 1):
                f = ws.cell(h["at"] - 1, c).value
                if isinstance(f, str) and f.startswith("=") and c != price_c:
                    vals.pop(L(c))                             # 수식 칸은 윗줄 수식을 따름
            if brk_c and not (h["newgrp"] and h["broker"]):
                vals[L(brk_c)] = None
            ins.setdefault(h["at"], []).append(vals)
        insert_rows(sx, ins, hdr + 1, last_col, keep)
    # 제목·머리글 날짜는 이어지는 보정(plan_sheet)이 시트 이름 기준으로 맞춘다
    return add_sheet_part(z, sx, new_title, after_title=src_title), used, notes, [
        dict(name=h["name"], ticker=h["ticker"], broker=h["broker"]) for h in added]


def add_year_div_sheet(plain, today, log=print):
    """올해 배당시트(YY)가 없으면 작년 시트 양식을 복사해 만든다(월별 값은 비움)."""
    wbf = openpyxl.load_workbook(io.BytesIO(plain))
    title = f"배당시트({today.year % 100:02d})"
    prev = sorted(n for n in wbf.sheetnames if re.fullmatch(r"배당시트\(\d{2}\)", n))
    if title in wbf.sheetnames or not prev or prev[-1] > title:
        return plain, []
    z = zipfile.ZipFile(io.BytesIO(plain))
    log(f"  {title} 새로 만드는 중… ({prev[-1]} 양식 복사)")
    parts, _ = copy_div_sheet(z, wbf, sheet_paths(z), prev[-1], title, today.year)
    return finalize_package(z, parts), [dict(sheet=title, date=f"{today.year}-01-01", source=prev[-1], used=[], trades=0,
                                               notes=["월별 칸은 비워 두었고, 달이 끝나면 배당·환율이 자동으로 채워짐"], added=[])]


def add_quarter_sheets(plain, txs, sheet_date, tmap, alias, today, log=print):
    """마지막 '미국주식_' 시트 뒤로 끝난 분기가 있으면 시트를 차례로 만든다. 반환: (새 엑셀 바이트, 만든 시트 목록)"""
    created = []
    while True:
        wbf = openpyxl.load_workbook(io.BytesIO(plain))
        us = sorted((sheet_date(n), i, n) for i, n in enumerate(wbf.sheetnames)
                    if n.startswith("미국주식_") and sheet_date(n))
        if not us:
            return plain, created
        last_d, _, last_t = us[-1]
        ends = quarter_ends(last_d, today)
        if not ends:
            return plain, created
        d = ends[0]
        title = quarter_title(d, last_t)
        if title in wbf.sheetnames or sheet_date(title) != d:
            return plain, created
        win = [(i, t) for i, t in txs if last_d.isoformat() < t["date"][:10] <= d.isoformat()]
        log(f"  {title} 새로 만드는 중… ({last_t} 복사, 그 사이 매수·매도 {len(win)}건 반영)")
        wbv = openpyxl.load_workbook(io.BytesIO(plain), data_only=True)
        z = zipfile.ZipFile(io.BytesIO(plain))
        parts, used, notes, added = build_quarter_sheet(z, wbf, wbv, sheet_paths(z), last_t, title, d, win, tmap, alias)
        plain = finalize_package(z, parts)
        created.append(dict(sheet=title, date=d.isoformat(), source=last_t, used=used, trades=len(used), notes=notes,
                            added=added))


# ─────────────────────────── 배당 입력 → 배당시트 ───────────────────────────

LBL = {"hold": "총보유액", "qty": "총보유주", "div": "총배당금(세후)", "dps": "주당배당금"}


def div_blocks(ws):
    """배당시트의 종목 블록: [{row(총 보유액 행), name, broker, rows{hold,qty,div,dps}}]"""
    lab_c = None
    for r in range(1, min(ws.max_row, 40) + 1):
        for c in range(1, 10):
            if str(ws.cell(r, c).value or "").replace(" ", "") == LBL["hold"]:
                lab_c = c
                break
        if lab_c:
            break
    if not lab_c:
        return [], None
    name_c, brk_c = lab_c - 2, lab_c - 1
    out, last_name = [], None
    for r in range(1, ws.max_row + 1):
        if str(ws.cell(r, lab_c).value or "").replace(" ", "") != LBL["hold"]:
            continue
        nm = ws.cell(r, name_c).value
        if isinstance(nm, str) and nm.strip():
            last_name = nm.strip()
        rows = {"hold": r}
        for k in ("qty", "div", "dps"):
            rows[k] = next((rr for rr in range(r + 1, r + 6) if str(ws.cell(rr, lab_c).value or "").replace(" ", "") == LBL[k]), None)
        out.append(dict(row=r, name=last_name, broker=str(ws.cell(r, brk_c).value or "").strip(), rows=rows))
    return out, lab_c


def _key(x):
    return re.sub(r"[^0-9A-Z가-힣&]", "", str(x or "").upper())


def match_block(blocks, ticker, name, broker, tmap, alias):
    want = {_key(ticker), _key(name)} - {""}
    cands = []
    for b in blocks:
        bn = b["name"] or ""
        keys = {_key(bn), _key(tmap.get(re.sub(r"\s+", " ", bn).strip().upper())), _key(alias.get(bn))} - {""}
        ok = bool(keys & want)
        if not ok and ticker and len(_key(bn)) == len(_key(ticker)) >= 3 and sorted(_key(bn)) == sorted(_key(ticker)):
            ok = True                                    # 철자 순서만 다른 경우(예: 티커 오타)
        if ok:
            cands.append(b)
    if not cands:
        return None
    if broker:
        kb = _key(broker)
        for b in cands:
            if kb and kb in _key(b["broker"]):
                return b
    return cands[0]


def copy_div_sheet(z, wbf, paths, src_title, new_title, year):
    """지난해 배당시트를 복사해 새 해 시트를 만든다(월별 입력값만 비움). 반환: (새 파트 dict, 새 시트 경로)"""
    from lxml import etree
    src_path = paths[src_title]
    nums = [int(m.group(1)) for n in z.namelist() for m in [re.fullmatch(r"xl/worksheets/sheet(\d+)\.xml", n)] if m]
    new_path = f"xl/worksheets/sheet{max(nums) + 1}.xml"
    ws = wbf[src_title]
    sx = SheetXML(z.read(src_path), ws)
    cols, _ = month_cols(ws)
    blocks, lab_c = div_blocks(ws)
    clear_rows = set()
    for b in blocks:
        clear_rows |= {v for v in b["rows"].values() if v}
    fx_row = next((r for r in range(1, ws.max_row + 1) for c in range(1, 7)
                   if str(ws.cell(r, c).value or "").replace(" ", "") == "월말환율"), None)
    if fx_row:
        clear_rows.add(fx_row)
    for r in clear_rows:
        for c in cols.values():
            if ws.cell(r, c).value is not None:
                sx.clear(f"{get_column_letter(c)}{r}")
    for r in range(1, 4):                                # 제목의 연도
        for c in range(1, 8):
            v = ws.cell(r, c).value
            if isinstance(v, str) and re.search(r"\d{4}\s*년", v):
                sx.set_text(f"{get_column_letter(c)}{r}", re.sub(r"\d{4}(\s*년)", f"{year}\\1", v, count=1))
    return add_sheet_part(z, sx, new_title, after_title=src_title, new_path=new_path), new_path


def add_sheet_part(z, sx, new_title, after_title=None, new_path=None):
    """복사해 고친 시트 XML(sx)을 통합문서에 새 시트로 붙인다. 반환: 바뀐/새 파트 dict
    after_title 이 있으면 그 시트 바로 뒤에, 없으면 맨 끝에 넣는다."""
    from lxml import etree
    if new_path is None:
        nums = [int(m.group(1)) for n in z.namelist() for m in [re.fullmatch(r"xl/worksheets/sheet(\d+)\.xml", n)] if m]
        new_path = f"xl/worksheets/sheet{max(nums) + 1}.xml"
    root = sx.root
    for el in list(root.iter()):                         # 원본 시트의 관계(인쇄설정·그림 등)는 가져가지 않음
        if el.tag in (f"{{{NS}}}drawing", f"{{{NS}}}legacyDrawing", f"{{{NS}}}tableParts"):
            el.getparent().remove(el)
            continue
        for a in [a for a in el.attrib if a.startswith(f"{{{RNS}}}")]:
            del el.attrib[a]
        if el.tag == f"{{{NS}}}sheetView":
            el.attrib.pop("tabSelected", None)
    parts = {new_path: sx.tobytes()}
    wb_xml = etree.fromstring(z.read("xl/workbook.xml"))
    rels = etree.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    rid_n = max(int(re.sub(r"\D", "", r.get("Id")) or 0) for r in rels) + 1
    rel = etree.SubElement(rels, rels[0].tag, Id=f"rId{rid_n}",
                           Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet",
                           Target=new_path.replace("xl/", "", 1))
    sheets = wb_xml.find(f"{{{NS}}}sheets")
    sid = max(int(x.get("sheetId")) for x in sheets) + 1
    el = etree.Element(f"{{{NS}}}sheet", name=new_title, sheetId=str(sid))
    el.set(f"{{{RNS}}}id", rel.get("Id"))
    pos = len(sheets)
    if after_title:
        pos = next((i + 1 for i, x in enumerate(sheets) if x.get("name") == after_title), pos)
    sheets.insert(pos, el)
    dn = wb_xml.find(f"{{{NS}}}definedNames")              # 시트 순서 번호로 걸린 이름(인쇄영역 등) 밀어주기
    if dn is not None:
        for d in dn:
            if d.get("localSheetId") is not None and int(d.get("localSheetId")) >= pos:
                d.set("localSheetId", str(int(d.get("localSheetId")) + 1))
    bv = wb_xml.find(f"{{{NS}}}bookViews")
    if bv is not None:
        for v in bv:
            for a in ("activeTab", "firstSheet"):
                if v.get(a) is not None and int(v.get(a)) >= pos:
                    v.set(a, str(int(v.get(a)) + 1))
    parts["xl/workbook.xml"] = etree.tostring(wb_xml, xml_declaration=True, encoding="UTF-8", standalone=True)
    parts["xl/_rels/workbook.xml.rels"] = etree.tostring(rels, xml_declaration=True, encoding="UTF-8", standalone=True)
    ct = z.read("[Content_Types].xml")
    ct = ct.replace(b"</Types>", f'<Override PartName="/{new_path}" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>'.encode())
    parts["[Content_Types].xml"] = ct
    return parts


def write_dividends(path, entries, mkt, tmap, alias, decrypt, out_dir, get_password=None, save=True, auto_cells=None):
    """배당 입력을 배당시트(YY)의 그 달 칸에 기록.
    entries: [{date, ticker, name, broker, amount(세후, 그 통화), qty, cost, dps}]
    같은 칸에 이미 값이 있으면 '=기존+새금액' 으로 이어 붙인다."""
    raw, plain, enc = decrypt(path)
    wbf = openpyxl.load_workbook(io.BytesIO(plain))
    wbv = openpyxl.load_workbook(io.BytesIO(plain), data_only=True)
    z = zipfile.ZipFile(io.BytesIO(plain))
    paths = sheet_paths(z)
    parts, results, sheets_x = {}, [], {}
    today = dt.date.today()
    for e in sorted(entries, key=lambda x: x["date"]):
        d = dt.date.fromisoformat(e["date"][:10])
        title = f"배당시트({d.year % 100:02d})"
        if title not in wbf.sheetnames and title not in paths:
            prev = sorted([n for n in wbf.sheetnames if re.fullmatch(r"배당시트\(\d{2}\)", n)])
            if not prev:
                results.append(dict(e, ok=False, msg="배당시트가 하나도 없어 엑셀에는 기록하지 못함"))
                continue
            new_parts, new_path = copy_div_sheet(z, wbf, paths, prev[-1], title, d.year)
            parts.update(new_parts)
            paths[title] = new_path
            src = wbf[prev[-1]]
            sheets_x[title] = (SheetXML(new_parts[new_path], src), src, None, True)
            results.append(dict(ok=True, msg=f"{title} 시트를 새로 만들었어요({prev[-1]} 양식 복사, 월별 값은 비움)", info=True))
        if title not in sheets_x:
            ws = wbf[title]
            sheets_x[title] = (SheetXML(z.read(paths[title]), ws), ws, wbv[title], False)
        sx, ws, wv, fresh = sheets_x[title]
        blocks, lab_c = div_blocks(ws)
        cols, _ = month_cols(ws)
        b = match_block(blocks, e.get("ticker"), e.get("name"), e.get("broker"), tmap, alias)
        if not b or d.month not in cols:
            results.append(dict(e, ok=False, msg="배당시트에 이 종목 줄이 없어 대시보드에만 기록"))
            continue
        L = get_column_letter(cols[d.month])

        def cur(r):
            """지금 칸 값(이번 실행에서 쓴 값 우선)"""
            key = f"{L}{r}"
            if key in sx.__dict__.setdefault("_mem", {}):
                return sx._mem[key]
            if fresh:
                return (None, None)
            return (ws.cell(r, cols[d.month]).value, num(wv.cell(r, cols[d.month]).value) if wv else None)

        r = b["rows"]["div"]
        f, v = cur(r)
        amt = round(float(e["amount"]), 4)
        ac = (auto_cells or {}).get(f"{title}!{L}{r}")
        if ac and num(f) is not None and abs(num(f) - float(ac["amount"])) < 0.005:
            f = None                                         # 자동으로 채운 추정값이면 직접 입력한 실제 금액으로 바꿈
        if f is None or f == "":
            sx.set_number(f"{L}{r}", amt); nf, nv = amt, amt
        else:
            base = f[1:] if isinstance(f, str) and f.startswith("=") else repr(f) if num(f) is not None else None
            if base is None:
                results.append(dict(e, ok=False, msg=f"{title} {L}{r} 칸에 글자가 있어 기록하지 못함"))
                continue
            nf = f"={base}+{amt:g}"; nv = (v or (f if num(f) is not None else 0)) + amt
            sx.set_formula(f"{L}{r}", nf, nv)
        sx._mem[f"{L}{r}"] = (nf, nv)
        for k, val in (("qty", e.get("qty")), ("hold", e.get("cost")), ("dps", e.get("dps"))):
            rr = b["rows"].get(k)
            if rr and val and cur(rr)[0] in (None, ""):
                sx.set_number(f"{L}{rr}", round(float(val), 6 if k == "qty" else 4))
                sx._mem[f"{L}{rr}"] = (val, val)
        fx_row = next((x for x in range(1, ws.max_row + 1) for c in range(1, 7)
                       if str(ws.cell(x, c).value or "").replace(" ", "") == "월말환율"), None)
        if fx_row and cur(fx_row)[0] in (None, "") and month_end(d.year, d.month) < today:
            fx, _ = mkt.fx(month_end(d.year, d.month))
            if fx:
                sx.set_number(f"{L}{fx_row}", fx); sx._mem[f"{L}{fx_row}"] = (fx, fx)
        results.append(dict(e, ok=True, msg=f"{title} {b['name']}{('(' + b['broker'] + ')') if b['broker'] else ''} {d.month}월 {L}{r} 칸에 기록"))
    for title, (sx, *_ ) in sheets_x.items():
        parts[paths[title]] = sx.tobytes()
    out = dict(results=results, saved=False)
    if save and any(x.get("ok") and not x.get("info") for x in results):
        out.update(saved=True, backup=save_package(path, raw, z, parts, enc, get_password, out_dir, tag="배당입력전"))
    return out


# ─────────────────────────── 배당시트 자동 관리 ───────────────────────────

HANGUL = re.compile(r"[가-힣]")
KR_ETF = re.compile(r"^\s*(TIGER|KODEX|ACE|SOL|RISE|PLUS|KBSTAR|ARIRANG|HANARO|KOSEF|TIMEFOLIO|KIWOOM|1Q)\b", re.I)


def _norm_label(v):
    return str(v or "").replace(" ", "").replace("₩", "\\").replace("\n", "")


def div_categories(blocks):
    """블록을 미국($) / 국내상장 해외ETF(원) / 국내주식(원) 으로 나눈다. 첫 한글 이름 블록부터 원화."""
    cat, won = {}, False
    for b in blocks:
        nm = b["name"] or ""
        if HANGUL.search(nm):
            won = True
        cat[b["row"]] = "usd" if not won else ("etf" if KR_ETF.search(nm) else "kr")
    return cat


def plan_div_totals(ws, year):
    """왼쪽 합계줄(미-$계 … 월 배당 계)과 오른쪽 '종합 배당소득' 표의 수식을 블록 구성대로 다시 만든다."""
    changes, notes = [], []
    blocks, lab_c = div_blocks(ws)
    cols, hdr = month_cols(ws)
    if not blocks or not cols:
        return changes, notes
    L = get_column_letter
    cat = div_categories(blocks)
    rows_of = lambda kind, k: [b["rows"][k] for b in blocks if cat[b["row"]] == kind and b["rows"].get(k)]
    usd_d, etf_d, kr_d = rows_of("usd", "div"), rows_of("etf", "div"), rows_of("kr", "div")
    usd_h, etf_h, kr_h = rows_of("usd", "hold"), rows_of("etf", "hold"), rows_of("kr", "hold")
    lab = {}
    for r in range(blocks[-1]["row"], ws.max_row + 1):
        for c in range(1, lab_c + 1):
            k = _norm_label(ws.cell(r, c).value)
            if k and k not in lab:
                lab[k] = r
    R = {k: lab.get(k) for k in ("미-$계", "한-\\계", "미-\\계", "미-$수익률", "한-\\수익률", "미-\\수익률", "월말환율", "원화환산액", "총투자액", "월배당계")}
    tot_c = next((c for c in range(max(cols.values()) + 1, max(cols.values()) + 3) if str(ws.cell(hdr, c).value or "").strip() == "계"), None)
    sumf = lambda C, rows: "+".join(f"{C}{r}" for r in rows) or "0"

    KUS, KKR, KETF = "미-$계", "한-\\계", "미-\\계"
    r_us, r_kr, r_etf, r_fx, r_conv = R[KUS], R[KKR], R[KETF], R["월말환율"], R["원화환산액"]
    first_c, last_c = L(min(cols.values())), L(max(cols.values()))

    def want(C, key, is_total):
        if key == KUS:
            return None if is_total else "=" + sumf(C, usd_d)
        if key == KKR:
            return f"=SUM({first_c}{r_kr}:{last_c}{r_kr})" if is_total else "=" + sumf(C, kr_d)
        if key == KETF:
            return None if is_total else "=" + sumf(C, etf_d)
        if key == "미-$수익률" and r_us:
            return f"=IFERROR({C}{r_us}/({sumf(C, usd_h)}),0)"
        if key == "한-\\수익률" and r_kr:
            return f"=IFERROR({C}{r_kr}/({sumf(C, kr_h)}),0)"
        if key == "미-\\수익률" and r_etf:
            return f"=IFERROR({C}{r_etf}/({sumf(C, etf_h)}),0)"
        if key == "원화환산액" and r_us and r_fx:
            return f"={C}{r_us}*{C}{r_fx}"
        if key == "총투자액" and r_fx:
            return f"=({sumf(C, etf_h + kr_h)})+{C}{r_fx}*({sumf(C, usd_h)})"
        if key == "월배당계" and r_conv and r_etf and r_kr:
            return f"={C}{r_conv}+{C}{r_etf}+{C}{r_kr}"
        return None

    refs = lambda f: sorted(re.findall(r"[A-Z]+\d+", f or ""))
    for key, r in R.items():
        if not r or key == "월말환율":
            continue
        fixed = 0
        targets = [(L(c), False) for c in cols.values()] + ([(L(tot_c), True)] if tot_c else [])
        for C, is_total in targets:
            f = want(C, key, is_total)
            if not f:
                continue
            old = ws.cell(r, column_index_from_string(C)).value
            if old is None and is_total:
                continue
            if isinstance(old, str) and old.startswith("=") and "#REF" not in old and refs(old) == refs(f):
                continue
            changes.append((f"{C}{r}", "fml", f, None, ""))
            fixed += 1
        if fixed:
            changes[-1] = changes[-1][:4] + (f"'{key}' 줄 수식 {fixed}칸: 모든 종목 블록 기준으로 다시 만듦(#REF!·빠진 종목·오타 참조 정리)",)

    # 오른쪽 '종합 배당소득' 표
    pos = next(((r, c) for r in range(1, 6) for c in range(lab_c + 1, ws.max_column + 1) if str(ws.cell(r, c).value or "").strip() == "종합 배당소득"), None)
    if not pos:
        return changes, notes
    rh = next((r for r in range(pos[0], pos[0] + 5) if any(str(ws.cell(r, c).value or "").strip() == "1월" for c in range(pos[1], pos[1] + 6))), None)
    if not rh:
        return changes, notes
    rcols = {}
    for c in range(pos[1], pos[1] + 20):
        m = re.fullmatch(r"\s*(\d{1,2})\s*월\s*", str(ws.cell(rh, c).value or ""))
        if m:
            rcols[int(m.group(1))] = c
    by_div = {b["rows"]["div"]: b for b in blocks if b["rows"].get("div")}
    name_rows, special, used = [], {}, set()
    r = rh + 1
    while r <= ws.max_row:
        nm = str(ws.cell(r, pos[1]).value or "").strip()
        if not nm:
            if r > rh + 3 and not any(ws.cell(r + i, pos[1]).value for i in range(1, 4)):
                break
            r += 1
            continue
        k = nm.replace(" ", "")
        if k in ("소계", "환산계", "합계", "국장"):
            special.setdefault(k, []).append(r)
        else:
            refs = set()
            for c in rcols.values():
                v = ws.cell(r, c).value
                if isinstance(v, str) and v.startswith("="):
                    refs |= {int(x) for x in re.findall(r"[A-Z]+(\d+)", v)}
            names = {by_div[x]["name"] for x in refs if x in by_div}
            grp = [b for b in blocks if b["name"] in names and b["rows"].get("div")]
            name_rows.append((r, nm, grp))
            used |= {b["row"] for b in grp}
        r += 1
    kr_grp = [b for b in blocks if cat[b["row"]] == "kr" and b["row"] not in used and b["rows"].get("div")]
    plans = list(name_rows) + [(x, "국장", kr_grp) for x in special.get("국장", [])]
    for r, nm, grp in plans:
        if not grp:
            continue
        fixed = 0
        for m, c in rcols.items():
            mc = L(cols[m]) if m in cols else None
            if not mc:
                continue
            f = "=" + "+".join(f"{mc}{b['rows']['div']}" for b in grp)
            old = ws.cell(r, c).value
            if isinstance(old, (int, float)) and old != 0:
                continue                                       # 직접 적은 숫자는 그대로
            if isinstance(old, str) and old.startswith("=") and "#REF" not in old and \
                    sorted(re.findall(r"[A-Z]+\d+", old)) == sorted(re.findall(r"[A-Z]+\d+", f)):
                continue
            changes.append((f"{L(c)}{r}", "fml", f, None, ""))
            fixed += 1
        if fixed:
            changes[-1] = changes[-1][:4] + (f"종합 배당소득 '{nm}' {fixed}칸: 같은 종목의 모든 계좌 블록 합으로",)
    # 합계 = 환산 계 + 원화 ETF 소계 + 국장
    sub, conv, tot, kj = special.get("소계", []), special.get("환산계", []), special.get("합계", []), special.get("국장", [])
    if tot and conv:
        won_sub = [x for x in sub if x > conv[0]]
        parts = [conv[0]] + won_sub[:1] + kj[:1]
        fixed = 0
        for m, c in rcols.items():
            f = "=" + "+".join(f"{L(c)}{x}" for x in parts)
            if not kj and r_kr and m in cols:                  # 국장 줄이 없으면 왼쪽 '한 - ₩ 계'를 바로 더함
                f += f"+{L(cols[m])}{r_kr}"
            old = ws.cell(tot[0], c).value
            if not (isinstance(old, str) and sorted(re.findall(r"[A-Z]+\d+", old)) == sorted(re.findall(r"[A-Z]+\d+", f))):
                changes.append((f"{L(c)}{tot[0]}", "fml", f, None, ""))
                fixed += 1
        if fixed:
            changes[-1] = changes[-1][:4] + (f"종합 배당소득 '합계' {fixed}칸: 달러 환산 + 국내상장 ETF + 국내주식(국장) 모두 포함",)
    left = [b["name"] for b in blocks if cat[b["row"]] != "kr" and b["row"] not in used and b["rows"].get("div")]
    for nm in dict.fromkeys(left):
        notes.append(f"'{nm}' 은 오른쪽 종합 배당소득 표에 줄이 없어 대시보드 합계에서 빠짐 — 표에 이름 줄을 하나 추가하면 다음부터 자동으로 채움")
    return changes, notes


def div_events(mkt, ticker):
    """[(락일, 그 당시 주식 수 기준 1주 배당)]"""
    c = mkt.chart(ticker) if ticker else None
    if not c:
        return []
    out = []
    for d, a in c.get("divs", []):
        f = 1.0
        for sd, ratio in c.get("splits", []):
            if sd >= d and ratio > 0:
                f *= ratio
        out.append((d, a * f))
    return out


def _block_values(ws, wv, b, cols, year):
    """{(연, 월): dict(qty, hold, div, dps)} — 숫자만"""
    out = {}
    for m, c in cols.items():
        x = {}
        for k in ("qty", "hold", "div", "dps"):
            r = b["rows"].get(k)
            x[k] = num(wv.cell(r, c).value) if r and wv is not None else None
        out[(year, m)] = x
    return out


LAGS = (0, 3, 7, 10, 14, 17, 20, 24, 28, 31, 35, 38, 42, 45)


def _pay_month(d, lag):
    x = dt.date.fromisoformat(d) + dt.timedelta(days=lag)
    return x.year, x.month


def _paid(events, y, m, lag):
    """락일 + lag 일(대략적인 지급일)이 (y, m) 에 드는 배당 합"""
    return sum(a for d, a in events if _pay_month(d, lag) == (y, m))


def fit_block(hist, events):
    """최근 기록된 달(배당>0)과 실제 배당을 맞춰 보고 (지급까지 걸리는 날 수, 세후 비율, 맞은 달 수) 를 찾는다.
    기록과 충분히 맞지 않으면 None (자동으로 채우지 않음)."""
    rec = [(ym, x) for ym, x in sorted(hist.items()) if (x.get("div") or 0) > 0 and (x.get("qty") or 0) > 0][-6:]
    if len(rec) < 2:
        return None
    best = None
    for lag in LAGS:
        ratios = []
        for (y, m), x in rec:
            g = x["qty"] * _paid(events, y, m, lag)
            if g > 0:
                ratios.append(x["div"] / g)
        good = sorted(q for q in ratios if 0.5 <= q <= 1.1)
        if len(good) < 2:
            continue
        med = good[len(good) // 2]
        tight = [q for q in good if abs(q / med - 1) <= 0.08]
        if len(tight) < max(2, 0.6 * len(rec)):
            continue
        cand = (len(tight), -lag, med)
        if best is None or cand > best:
            best = cand
    if not best:
        return None
    return dict(k=-best[1], ratio=best[2], hits=best[0], months=len(rec))


def _edit1(a, b):
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) <= 1 or sorted(a) == sorted(b)
    s, t = (a, b) if len(a) < len(b) else (b, a)
    return any(s == t[:i] + t[i + 1:] for i in range(len(t)))


def ticker_candidates(name, tmap, alias, kr_cands):
    nm = (name or "").strip()
    up = re.sub(r"\s+", " ", nm).upper()
    out = [tmap.get(up), alias.get(nm), (alias.get(nm.upper()) or None)]
    if not HANGUL.search(nm):
        key = re.sub(r"[^A-Z]", "", up)
        if re.fullmatch(r"[A-Z.]{1,6}", up):
            out.append(up)
        us = {t for t in tmap.values() if t and re.fullmatch(r"[A-Z.]{1,6}", t)}
        out += sorted(t for t in us if len(key) >= 3 and _edit1(key, t.replace(".", "")))
    if kr_cands and (HANGUL.search(nm) or not out[0]):
        out += kr_cands(nm)
    return [t for t in dict.fromkeys(x for x in out if x)]


def plan_div_auto(ws, wv, year, mkt, today, tmap, alias, kr_cands, txs, prev=None, held=None):
    """끝난 달의 빈 칸(총 배당금·보유주·주당배당·보유액)을 실제 배당 이력으로 채운다.
    시트에 이미 적힌 마지막 달 다음부터만 채우고, 직접 적은 값은 건드리지 않는다.
    종목·계좌 블록마다 지난 기록으로 '지급 달·세후 비율'을 맞춰 보고, 기록과 맞지 않으면 건너뛴다."""
    changes, notes, filled = [], [], []
    blocks, _ = div_blocks(ws)
    cols, _ = month_cols(ws)
    if not blocks or not cols:
        return changes, notes, filled
    L = get_column_letter
    cat = div_categories(blocks)
    last_m = 0
    for b in blocks:
        r = b["rows"].get("div")
        for m, c in cols.items():
            if r and (num(wv.cell(r, c).value) or 0) > 0:
                last_m = max(last_m, m)
    todo = [m for m in sorted(cols) if m > last_m and month_end(year, m) < today]
    if not todo:
        return changes, notes, filled
    need_q, manual = [], []
    pblocks = div_blocks(prev[0])[0] if prev else []
    pcols = month_cols(prev[0])[0] if prev else {}
    for b in blocks:
        if not b["rows"].get("div") or not b["name"]:
            continue
        hist = _block_values(ws, wv, b, cols, year)
        pb = next((x for x in pblocks if x["name"] == b["name"] and _key(x["broker"]) == _key(b["broker"])), None) \
            or next((x for x in pblocks if x["name"] == b["name"]), None)
        if pb:
            hist.update(_block_values(prev[0], prev[1], pb, pcols, year - 1))
        last = max((ym for ym, x in hist.items() if x.get("qty")), default=None)
        # 주식 수가 빈 달은 앞 달 값을 이어 씀(기록 맞춰보기용)
        q = None
        for ym in sorted(hist):
            if hist[ym].get("qty"):
                q = hist[ym]["qty"]
            elif q is not None:
                hist[ym]["qty"] = q
        fit, tk = None, None
        cands = ticker_candidates(b["name"], tmap, alias, kr_cands)
        for t in cands:
            ev = div_events(mkt, t)
            f = fit_block(hist, ev) if ev else None
            if f and (fit is None or (f["hits"], -cands.index(t)) > (fit["hits"], -cands.index(tk))):
                fit, tk = f, t
        if not fit:
            # 지금 보유 중인 미국 종목만 알려 줌(국내 종목은 보유주 안내로, 판 종목은 생략)
            if cat[b["row"]] == "usd" and any((x.get("div") or 0) > 0 for x in hist.values()) \
                    and (held is None or any(t.upper() in held for t in cands)):
                manual.append(b["name"] + ("(" + " ".join(b["broker"].split()) + ")" if b["broker"] else ""))
            continue
        ev = div_events(mkt, tk)
        won = cat[b["row"]] != "usd"
        if not won and held is not None and tk.upper() not in held:
            continue                                           # 지금 안 갖고 있는 종목(매도) — 채우지 않음
        splits = ((mkt.chart(tk) or {}).get("splits", []))
        brokers = [_key(x) for x in re.split(r"[+,/·]|\s{2,}|\n", b["broker"] or "") if _key(x)]
        if not last:
            continue
        qty, hold = hist[last]["qty"], hist[last].get("hold")
        since = month_end(*last)
        base_day, done_splits = since.isoformat(), set()
        mine = [t for t in txs or [] if t.get("type") in ("buy", "sell") and (t.get("ticker") or "").upper() == tk.upper()
                and (not brokers or any(k in _key(t.get("broker")) or _key(t.get("broker")) in k for k in brokers))]
        for m in todo:
            c = cols[m]
            r = b["rows"]["div"]
            if wv.cell(r, c).value not in (None, ""):
                continue
            dps = _paid(ev, year, m, fit["k"])
            ex_dates = [d for d, _ in ev if _pay_month(d, fit["k"]) == (year, m)]
            upto = max(ex_dates) if ex_dates else month_end(year, m).isoformat()
            mine_q = num(wv.cell(b["rows"]["qty"], c).value) if b["rows"].get("qty") else None
            if won:
                # 국내 상장 종목은 매수 기록이 대시보드에 없어 주식 수를 알 수 없음 → 그 달 보유주를 적어둔 경우만 계산
                if not mine_q:
                    if dps > 0:
                        need_q.append(f"{b['name']}{'(' + b['broker'].replace(chr(10), ' ') + ')' if b['broker'] else ''} {m}월")
                    continue
                qty = mine_q
            for sd, ratio in splits:                           # 그 사이 분할·병합(기록한 날 당일 분할 포함)
                if base_day <= sd <= upto and ratio > 0 and sd not in done_splits:
                    qty *= ratio
                    done_splits.add(sd)
            for t in sorted(mine, key=lambda x: x["date"]):
                if since.isoformat() < t["date"][:10] < upto:
                    tq, tp = float(t.get("qty") or 0), float(t.get("price") or 0)
                    if t["type"] == "buy":
                        hold = (hold or 0) + tq * tp; qty += tq
                    else:
                        if qty:
                            hold = (hold or 0) * max(qty - tq, 0) / qty
                        qty = max(qty - tq, 0)
            since = dt.date.fromisoformat(upto) - dt.timedelta(days=1) if ex_dates else month_end(year, m)
            if mine_q:
                qty = mine_q                                   # 그 달 보유주를 직접 적었으면 그 값
            if dps <= 0 or qty <= 0:
                continue
            amt = round(qty * dps * fit["ratio"], 0 if won else 2)
            changes.append((f"{L(c)}{r}", "num", amt, None,
                            f"{b['name']}{'(' + b['broker'] + ')' if b['broker'] else ''} {m}월 배당 {amt:,} "
                            f"= {qty:g}주 × {dps:g} × 세후 {fit['ratio']:.3f} ({tk}, 지난 {fit['months']}달 중 {fit['hits']}달로 확인)"))
            filled.append(dict(month=f"{year}-{m:02d}", ticker=tk, name=b["name"], broker=b["broker"], cell=f"{L(c)}{r}", amount=amt))
            for k, v in (("qty", round(qty, 6)), ("dps", round(dps, 4)), ("hold", round(hold, 2) if hold else None)):
                rr = b["rows"].get(k)
                if rr and v and wv.cell(rr, c).value in (None, ""):
                    changes.append((f"{L(c)}{rr}", "num", v, None, ""))
    if manual:
        notes.append("배당 시기·금액이 들쭉날쭉해 자동으로 못 채운 종목(받은 금액만 직접 입력): " + ", ".join(manual))
    if need_q:
        notes.append("국내 상장 종목은 그 달 '총 보유주'만 적어두면 다음에 켤 때 배당금·주당배당이 자동으로 채워져요: " + ", ".join(need_q))
    return changes, notes, filled


def dividend_changes(wbv, mkt, tmap, sheet_date, today):
    """가장 최근 분기말 시트 보유 종목들의 주당배당 변동(2024년~오늘). 금액은 현재 주식 수 기준."""
    sheets = [(sheet_date(n), n) for n in wbv.sheetnames if n.startswith("미국주식_") and sheet_date(n)]
    sheets = [x for x in sheets if x[0] < today]
    if not sheets:
        return []
    ws = wbv[max(sheets)[1]]
    names = {}
    for row in ws.iter_rows(min_row=4, values_only=True):
        if any(v in ("합계", "매도") for v in row[:3]):
            break
        for v in row[2:5]:
            if isinstance(v, str):
                t = tmap.get(re.sub(r"\s+", " ", v).strip().upper())
                if t and t not in names:
                    names[t] = v.strip()
    out = []
    for t, nm in names.items():
        c = mkt.chart(t)
        ev = [(d, a) for d, a in (c or {}).get("divs", []) if d >= "2024-01-01"]
        if not ev:
            continue
        n12 = len([1 for d, _ in ev if d > (today - dt.timedelta(days=365)).isoformat()])
        fq = freq_of(n12)
        steps = [ev[0]]
        for d, a in ev[1:]:
            if abs(a - steps[-1][1]) > max(0.0006, 0.01 * steps[-1][1]):
                steps.append((d, a))
        amts = [a for _, a in ev]
        variable = len(steps) > 5
        first, last = ev[0][1], ev[-1][1]
        out.append(dict(name=nm, ticker=t, freq=FREQ_TEXT.get(fq, "중단"), first=round(first, 4), firstDate=ev[0][0],
                        latest=round(last, 4), latestDate=ev[-1][0], change=round((last / first - 1) * 100, 1) if first else None,
                        variable=variable, lo=round(min(amts), 4), hi=round(max(amts), 4),
                        steps=[dict(date=d, amt=round(a, 4)) for d, a in steps][-8:],
                        stopped=fq == 0))
    out.sort(key=lambda x: -(abs(x["change"] or 0)))
    return out


def report_text(res):
    lines = [f"[{res['file']}] 수정 {res['total']}곳" + (f"  (원본 백업: {res.get('backup')})" if res.get("saved") else "")]
    for c in res.get("created", []):
        lines.append(f"\n■ 새 시트 {c['sheet']} 만듦 ({c['source']} 복사, 대시보드에 입력한 매수·매도 {c['trades']}건 반영)")
        for n in c["notes"]:
            lines.append(f"  [참고] {n}")
    for s in res["sheets"]:
        lines.append(f"\n■ {s['sheet']}  기준일 {s['date']}  환율 {s['fx']}")
        for c in s["changes"]:
            lines.append(f"  {c['cell']:>6}  {c['why']}")
        for n in s["notes"]:
            lines.append(f"  [참고] {n}")
        if not s["changes"] and not s["notes"]:
            lines.append("  고칠 것 없음")
    if res.get("dividends"):
        lines.append("\n■ 배당 변동 (2024년~현재, 주당·현재 주식 수 기준)")
        for d in res["dividends"]:
            if d["variable"]:
                lines.append(f"  {d['name']}({d['ticker']}) {d['freq']}: 매번 달라짐 {d['lo']}~{d['hi']}, 최근 {d['latest']} ({d['latestDate']})")
            else:
                path = " → ".join(f"{x['amt']}({x['date'][:7]})" for x in d["steps"])
                lines.append(f"  {d['name']}({d['ticker']}) {d['freq']}: {path}  [{d['change']:+}%]")
    return "\n".join(lines)
