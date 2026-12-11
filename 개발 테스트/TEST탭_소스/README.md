# TEST 탭 소스 (참고용 사본)

포털의 TEST 탭 화면 코드를 공유하기 위해 복사해 둔 파일입니다. **실제로 도는 파일은 자금포털 PC의 `통합포털/` 폴더**에 있으므로 여기서 고쳐도 화면은 바뀌지 않습니다. 바라는 변경은 문서에 적어 포털 담당에게 요청하세요.

| 파일 | 역할 |
|---|---|
| `devtest_routes.py` | `/test` 화면·문서 읽기·"GitHub에서 최신 받기"(git pull)·접근권한 확인 |
| `devtest.html` | TEST 탭 화면 |

포털 `app.py`에는 다음 두 곳이 연결되어 있습니다.

- `HUB_SECTIONS`에 `{'id': 'test', 'label': '🧪 TEST (개발 테스트)'}` — 관리자 접근권한 화면에 칸이 생깁니다.
- `devtest_routes.register(app, login_required, current_user, _test_access_ok)` — `_test_access_ok`가 관리자 > 개인 설정 > 팀 설정 > 기본 전체 허용 순으로 확인합니다.
