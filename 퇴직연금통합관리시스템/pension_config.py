# -*- coding: utf-8 -*-
"""퇴직연금 대시보드 '⚙️ 관리' 페이지 비밀번호.

비밀번호는 이 파일(깃에 올라감)에 적지 않는다. data/admin_password.txt 한 줄에 적어 두거나
환경변수 PENSION_ADMIN_PASSWORD 로 준다(그 파일은 깃에 올리지 않는다).
둘 다 없으면 아무도 알 수 없는 임시값을 써서 관리 화면 로그인이 되지 않는다."""
import os
import secrets

_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "admin_password.txt")


def _read():
    value = os.environ.get("PENSION_ADMIN_PASSWORD", "").strip()
    if value:
        return value
    try:
        with open(_FILE, encoding="utf-8-sig") as f:
            return f.read().strip()
    except OSError:
        return ""


ADMIN_PASSWORD = _read() or secrets.token_hex(32)
