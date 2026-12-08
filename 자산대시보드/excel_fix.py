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
    return changes, notes


# ─────────────────────────── 실행 ───────────────────────────

def fix_portfolio(path, mkt, tmap, alias, decrypt, sheet_date, out_dir, save=True, log=print, get_password=None):
    """path 엑셀을 고쳐 같은 자리에 저장(원본은 out_dir/백업). 반환: 보고서 dict"""
    raw, plain, enc = decrypt(path)
    wbf = openpyxl.load_workbook(io.BytesIO(plain))
    wbv = openpyxl.load_workbook(io.BytesIO(plain), data_only=True)
    z = zipfile.ZipFile(io.BytesIO(plain))
    paths = sheet_paths(z)
    replaced, report = {}, []
    today = dt.date.today()
    for ws in wbf.worksheets:
        if not ws.title.startswith("미국주식_"):
            continue
        date = sheet_date(ws.title)
        if not date or date >= today:
            continue
        fx, _ = mkt.fx(date)
        log(f"  {ws.title} ({date}) 확인 중…")
        changes, notes = plan_sheet(ws, wbv[ws.title], date, mkt, tmap, alias, fx)
        report.append(dict(sheet=ws.title, date=date.isoformat(), fx=fx, changes=[dict(cell=c[0], why=c[4]) for c in changes if c[4]], notes=notes))
        if not changes:
            continue
        sx = SheetXML(z.read(paths[ws.title]), ws)
        for ref, kind, val, cached, _ in changes:
            if kind == "num":
                sx.set_number(ref, val)
            elif kind == "fml":
                sx.set_formula(ref, val, cached)
            elif kind == "clear":
                sx.clear(ref)
            else:
                sx.set_text(ref, val)
        replaced[paths[ws.title]] = sx.tobytes()
    total = sum(len(s["changes"]) for s in report)
    result = dict(file=os.path.basename(path), total=total, sheets=report, saved=False,
                  dividends=dividend_changes(wbv, mkt, tmap, sheet_date, today))
    if not replaced or not save:
        return result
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
    backup = os.path.join(bdir, f"{stem}_보정전_{dt.datetime.now():%Y%m%d-%H%M%S}{ext}")
    with open(backup, "wb") as f:
        f.write(raw)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(new_raw)
    os.replace(tmp, path)
    result.update(saved=True, backup=backup)
    return result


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
