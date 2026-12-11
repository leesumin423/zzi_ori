# -*- coding: utf-8 -*-
"""TEST 탭 — 통합자금포털 수정 방법 논의.

GitHub 저장소(zzi_ori)의 '개발 테스트' 폴더에 있는 마크다운 문서를 그대로 보여 준다.
문서는 포털에서 고치지 않고 GitHub(브랜치 → Pull Request → 합치기)로 고친 뒤,
이 PC에서 '최신 받기'(git pull)를 하면 화면에 반영된다. app.py에서 register(app, ...)로 붙인다.
접근권한: 관리자 화면(팀별·개인별 접근권한)의 '🧪 TEST' 항목 — app.py가 넘겨 주는 access_ok(user)로 확인한다.
문서 목록: 아래 DOCS(고정 순서) 뒤에, '개발 테스트' 폴더에 새로 생긴 .md 파일은 코드 수정 없이 자동으로 탭에 붙는다.
"""
import html
import os
import re
import subprocess

from urllib.parse import quote

from flask import abort, flash, jsonify, redirect, render_template, request, send_from_directory, url_for

HERE = os.path.dirname(os.path.abspath(__file__))
DOC_DIR = "개발 테스트"


def _find_repo():
    """문서가 있는 저장소 위치. ① 환경변수 DEVTEST_REPO ② 이 파일에서 위로 올라가며 '개발 테스트' 폴더가 있는 곳
    (저장소 안에서 로컬 실행할 때) ③ 자금포털 PC의 기본 위치(통합포털 옆 zzi_ori_개발테스트)."""
    env = os.environ.get("DEVTEST_REPO")
    if env:
        return env
    d = HERE
    for _ in range(4):
        if os.path.isdir(os.path.join(d, DOC_DIR)):
            return d
        d = os.path.dirname(d)
    return os.path.normpath(os.path.join(HERE, "..", "zzi_ori_개발테스트"))


REPO = _find_repo()
DOCS = {
    "discuss": ("통합포털_수정논의.md", "수정 논의"),
    "stock": ("삼성_하이닉스_현황.md", "삼성·하이닉스 현황"),
    "manual": ("동시개발_통합매뉴얼.md", "동시 개발 매뉴얼"),
    "howto": ("README.md", "폴더 안내"),
    "rnr": ("통합_RNR_제안.md", "R&R 제안"),
}


def _all_docs():
    """고정 문서(DOCS) + 폴더에서 새로 발견한 .md(맨 앞 '# 제목'을 탭 이름으로). 키는 파일명에서 확장자를 뺀 것."""
    known = {v[0] for v in DOCS.values()}
    folder = os.path.join(REPO, DOC_DIR)
    docs = {k: v for k, v in DOCS.items() if os.path.isfile(os.path.join(folder, v[0]))}
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return docs
    for fn in names:
        if not fn.lower().endswith(".md") or fn in known or fn.startswith((".", "~")):
            continue
        label = fn[:-3]
        try:
            with open(os.path.join(folder, fn), encoding="utf-8") as f:
                for ln in f:
                    if ln.startswith("# "):
                        label = ln[2:].strip()[:30] or label
                        break
        except OSError:
            continue
        docs[fn[:-3]] = (fn, label)
    return docs


def _git(*args, timeout=60):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    p = subprocess.run(["git", "-c", "core.quotepath=off", "-C", REPO, *args], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env)
    return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()


def _inline(s):
    s = html.escape(s, quote=False)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2" target="_blank" rel="noopener">\1</a>', s)
    return s


IMG_EXT = (".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp")
IMG_LINE = re.compile(r"^\s*!\[([^\]]*)\]\(([^)\s]+)\)\s*$")


def _safe_asset(rel):
    """'개발 테스트' 폴더 안의 이미지 상대경로만 허용한다(외부 주소·상위 폴더·절대경로 금지)."""
    rel = rel.replace("\\", "/")
    parts = rel.split("/")
    if (not rel or rel.startswith("/") or ":" in rel or any(p in ("", ".", "..") for p in parts)
            or not rel.lower().endswith(IMG_EXT)):
        return None
    return rel


def _image(alt, rel):
    rel = _safe_asset(rel)
    if not rel:
        return f'<p class="mut">[이미지를 표시할 수 없습니다: {html.escape(alt)}]</p>'
    src = "/test/asset/" + quote(rel)
    return (f'<figure><img src="{src}" alt="{html.escape(alt, quote=True)}" loading="lazy">'
            + (f"<figcaption>{html.escape(alt)}</figcaption>" if alt else "") + "</figure>")


def _cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def md_to_html(text):
    """문서에 쓰는 마크다운(제목·표·목록·코드·인용·문단)만 처리하는 작은 변환기. 내용은 항상 이스케이프한다."""
    lines = text.replace("\r\n", "\n").split("\n")
    out, i, n = [], 0, len(lines)
    while i < n:
        ln = lines[i]
        if ln.strip().startswith("```"):
            i += 1
            buf = []
            while i < n and not lines[i].strip().startswith("```"):
                buf.append(lines[i])
                i += 1
            i += 1
            out.append("<pre>" + html.escape("\n".join(buf)) + "</pre>")
        elif IMG_LINE.match(ln):
            m = IMG_LINE.match(ln)
            out.append(_image(m.group(1), m.group(2)))
            i += 1
        elif re.match(r"^#{1,4}\s", ln):
            lv = len(ln) - len(ln.lstrip("#"))
            out.append(f"<h{lv}>{_inline(ln[lv:].strip())}</h{lv}>")
            i += 1
        elif ln.lstrip().startswith("|") and i + 1 < n and re.match(r"^\s*\|[\s:|-]+\|\s*$", lines[i + 1]):
            head = _cells(ln)
            i += 2
            rows = []
            while i < n and lines[i].lstrip().startswith("|"):
                rows.append(_cells(lines[i]))
                i += 1
            t = "<table><thead><tr>" + "".join(f"<th>{_inline(c)}</th>" for c in head) + "</tr></thead><tbody>"
            for r in rows:
                t += "<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>"
            out.append(t + "</tbody></table>")
        elif re.match(r"^\s*([-*]|\d+\.)\s+", ln):
            tag = "ol" if re.match(r"^\s*\d+\.", ln) else "ul"
            items = []
            while i < n and re.match(r"^\s*([-*]|\d+\.)\s+", lines[i]):
                items.append(re.sub(r"^\s*([-*]|\d+\.)\s+", "", lines[i]))
                i += 1
            out.append(f"<{tag}>" + "".join(f"<li>{_inline(x)}</li>" for x in items) + f"</{tag}>")
        elif ln.startswith(">"):
            buf = []
            while i < n and lines[i].startswith(">"):
                buf.append(lines[i].lstrip(">").strip())
                i += 1
            out.append("<blockquote>" + _inline(" ".join(buf)) + "</blockquote>")
        elif not ln.strip():
            i += 1
        else:
            buf = []
            while i < n and lines[i].strip() and not re.match(r"^(#{1,4}\s|```|>|\s*\|)", lines[i]) \
                    and not re.match(r"^\s*([-*]|\d+\.)\s+", lines[i]) and not IMG_LINE.match(lines[i]):
                buf.append(lines[i].strip())
                i += 1
            out.append("<p>" + _inline(" ".join(buf)) + "</p>")
    return "\n".join(out)


def _doc_info(fname):
    path = f"{DOC_DIR}/{fname}"
    rc, o, _ = _git("log", "-1", "--date=format:%Y-%m-%d %H:%M", "--format=%h|%an|%ad|%s", "--", path)
    parts = o.split("|", 3) if rc == 0 and o else []
    dirty = _git("status", "--porcelain", "--", path)[1] != ""
    return {"hash": parts[0], "author": parts[1], "date": parts[2], "subject": parts[3]} if len(parts) == 4 else None, dirty


def register(app, login_required, current_user, access_ok=None):
    def _allowed():
        return access_ok is None or access_ok(current_user())

    def _deny_json():
        return jsonify({"ok": False, "error": "TEST 탭에 대한 접근 권한이 없습니다."}), 403

    @app.route("/test")
    @login_required
    def devtest():
        if not _allowed():
            flash("TEST 화면에 대한 접근 권한이 없습니다.", "error")
            return redirect(url_for("portal"))
        return render_template("devtest.html", docs=[(k, v[1]) for k, v in _all_docs().items()])

    @app.route("/test/api/doc")
    @login_required
    def devtest_doc():
        if not _allowed():
            return _deny_json()
        key = request.args.get("name") or "discuss"
        docs = _all_docs()
        if key not in docs:
            return jsonify({"ok": False, "error": "없는 문서입니다."}), 404
        fname = docs[key][0]
        path = os.path.join(REPO, DOC_DIR, fname)
        if not os.path.isfile(path):
            return jsonify({"ok": False, "error": "문서를 찾을 수 없습니다. 저장소 위치를 확인해 주세요: " + REPO}), 404
        with open(path, encoding="utf-8") as f:
            body = f.read()
        info, dirty = _doc_info(fname)
        return jsonify({"ok": True, "html": md_to_html(body), "commit": info, "dirty": dirty})

    @app.route("/test/asset/<path:rel>")
    @login_required
    def devtest_asset(rel):
        """문서에 넣은 이미지(차트 등). SVG 안의 스크립트가 돌지 않도록 CSP로 막는다."""
        if not _allowed():
            abort(403)
        rel = _safe_asset(rel)
        if not rel:
            abort(404)
        resp = send_from_directory(os.path.join(REPO, DOC_DIR), rel, max_age=0)
        resp.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    @app.route("/test/api/status")
    @login_required
    def devtest_status():
        if not _allowed():
            return _deny_json()
        if not os.path.isdir(REPO):
            return jsonify({"ok": False, "error": "저장소 폴더가 없습니다: " + REPO}), 404
        rc, branch, _ = _git("branch", "--show-current")
        rc2, remote, _ = _git("remote", "get-url", "origin")
        return jsonify({"ok": True, "branch": branch if rc == 0 else "", "remote": remote if rc2 == 0 else ""})

    @app.route("/test/api/pull", methods=["POST"])
    @login_required
    def devtest_pull():
        if not _allowed():
            return _deny_json()
        rc, branch, _ = _git("branch", "--show-current")
        if rc != 0 or not branch:
            return jsonify({"ok": False, "error": "브랜치를 확인하지 못했습니다."}), 500
        try:
            rc, o, e = _git("pull", "--ff-only", "origin", branch, timeout=90)
        except subprocess.TimeoutExpired:
            return jsonify({"ok": False, "error": "GitHub 응답이 늦어 중단했습니다. 잠시 뒤 다시 시도해 주세요."}), 504
        if rc != 0:
            msg = (e or o).splitlines()
            if any("couldn't find remote ref" in m for m in msg):
                return jsonify({"ok": False, "error": f"'{branch}' 브랜치가 아직 GitHub에 올라가 있지 않습니다."}), 400
            return jsonify({"ok": False, "error": (msg[-1] if msg else "받기에 실패했습니다.")[:300]}), 400
        return jsonify({"ok": True, "message": o.splitlines()[-1] if o else "최신 상태입니다."})
