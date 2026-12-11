# -*- coding: utf-8 -*-
"""TEST 탭만 내 PC에서 띄워 보는 실행 파일 (포털·로그인 없이).

사용법 (저장소를 받은 폴더에서):
    pip install flask
    python "개발 테스트/TEST탭_소스/로컬실행/로컬실행.py"
    → 브라우저에서 http://127.0.0.1:9188/test

- 화면 코드(devtest_routes.py, templates/devtest.html)를 고치고 서버를 다시 켜면 바로 확인됩니다.
- 문서는 내가 받은 저장소의 '개발 테스트' 폴더를 그대로 읽습니다.
- 로그인·접근권한은 없습니다(내 PC 안에서만 열립니다). 포트를 바꾸려면 환경변수 PORT를 지정하세요.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.dirname(HERE)          # TEST탭_소스
sys.path.insert(0, SRC)

from flask import Flask, redirect  # noqa: E402

import devtest_routes  # noqa: E402

app = Flask(__name__, template_folder=os.path.join(SRC, "templates"),
            static_folder=os.path.join(HERE, "static"), static_url_path="/static")
app.secret_key = "local-only"
app.add_url_rule("/", "index", lambda: redirect("/test"))
app.add_url_rule("/portal", "portal", lambda: redirect("/test"))   # 권한 없음 안내 후 이동하는 자리(로컬은 쓰이지 않음)
devtest_routes.register(app, lambda f: f, lambda: {"is_admin": 1})

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "9188"))
    print(f"문서 위치: {devtest_routes.REPO}")
    print(f"열기: http://127.0.0.1:{port}/test   (끄기: Ctrl+C)")
    app.run(host="127.0.0.1", port=port)
