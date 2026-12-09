"""실행기가 켜질 때 GitHub에서 대시보드 프로그램 파일만 최신으로 받아 바꾼다.

- data/ · cache/ · output/ (엑셀·기록·시세) 은 절대 건드리지 않는다.
- 인터넷이 안 되거나 받다가 문제가 생기면 지금 있는 파일로 그대로 실행한다.
- 지금 실행 중인 실행기(자산대시보드_실행하기.bat)는 바꾸면 깨질 수 있어 건드리지 않는다.
"""
import os
import sys
import urllib.parse
import urllib.request

REPO = "leesumin423/zzi_ori"
BRANCH = "claude/modest-dijkstra-x47az6"
FOLDER = "자산대시보드"
FILES = ["asset_dashboard.py", "excel_fix.py", "dashboard.html", "updater.py", "README.md", "엑셀_보정하기.bat"]
BASE = os.path.dirname(os.path.abspath(__file__))


def latest_commit():
    """브랜치의 최신 커밋 번호. raw 주소는 몇 분간 옛 파일을 줄 수 있어, 커밋 번호로 정확히 최신 파일을 받는다."""
    try:
        req = urllib.request.Request("https://api.github.com/repos/{}/commits/{}".format(REPO, urllib.parse.quote(BRANCH)),
                                     headers={"User-Agent": "asset-dashboard-updater", "Accept": "application/vnd.github.sha"})
        with urllib.request.urlopen(req, timeout=8) as r:
            sha = r.read().decode().strip()
        return sha if len(sha) == 40 else None
    except Exception:
        return None


REF = None


def fetch(name):
    url = "https://raw.githubusercontent.com/{}/{}/{}/{}".format(
        REPO, urllib.parse.quote(REF or BRANCH), urllib.parse.quote(FOLDER), urllib.parse.quote(name))
    req = urllib.request.Request(url, headers={"User-Agent": "asset-dashboard-updater", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return r.read()


def main():
    import urllib.error
    global REF
    REF = latest_commit()
    new = {}
    try:
        for f in FILES:
            try:
                new[f] = fetch(f)
            except urllib.error.HTTPError as e:
                if e.code != 404:               # 저장소에 아직 없는 파일은 건너뜀
                    raise
    except Exception:
        print("   (인터넷 연결이 없어 지금 버전으로 실행합니다)")
        return
    for f, data in new.items():                 # 파이썬 파일은 문법 확인 후에만 교체
        if f.endswith(".py"):
            try:
                compile(data, f, "exec")
            except SyntaxError:
                print("   (받은 업데이트에 문제가 있어 지금 버전으로 실행합니다)")
                return
    changed = []
    for f, data in new.items():
        path = os.path.join(BASE, f)
        try:
            with open(path, "rb") as fh:
                if fh.read() == data:
                    continue
        except FileNotFoundError:
            pass
        tmp = path + ".new"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
        changed.append(f)
    tag = " ({})".format(REF[:7]) if REF else ""
    print("   최신 버전으로 업데이트했습니다{}: ".format(tag) + ", ".join(changed) if changed else "   이미 최신 버전입니다{}.".format(tag))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:                       # 업데이트 실패가 실행을 막지 않도록
        print("   (업데이트 확인 생략: {})".format(e))
    sys.exit(0)
