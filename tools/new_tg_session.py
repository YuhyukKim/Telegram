"""GitHub Actions 전용 텔레그램 로그인 문자열(StringSession) 만들기 — PC에서 1회 실행.

  pip install telethon
  python tools/new_tg_session.py

- 작업 폴더의 .env에서 TG_API_ID / TG_API_HASH를 읽는다(없으면 입력받음).
- 전화번호 → 텔레그램 앱으로 온 코드(→ 2단계 비밀번호) 입력 후 긴 문자열이 출력된다.
- 그 문자열을 GitHub 저장소 Settings > Secrets and variables > Actions 에 TG_SESSION 으로 등록한다.
- PC의 issue.session과는 별개의 '새 로그인'이라 동시에 써도 충돌하지 않는다.
- 이 문자열은 계정 로그인 그 자체다. 채팅·메모·파일 어디에도 남기지 말 것.
  필요 없어지면 텔레그램 앱 > 설정 > 기기(Devices)에서 해당 세션을 종료하면 무효화된다.
"""
import os
from telethon.sync import TelegramClient
from telethon.sessions import StringSession

env = {}
p = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '.env')
if os.path.exists(p):
    for l in open(p, encoding='utf-8-sig'):
        if '=' in l:
            k, v = l.strip().split('=', 1); env[k.strip()] = v.strip()
api_id = int(env.get('TG_API_ID') or input('TG_API_ID: '))
api_hash = env.get('TG_API_HASH') or input('TG_API_HASH: ')

with TelegramClient(StringSession(), api_id, api_hash, device_model='EvenResearch GitHub Actions') as c:
    me = c.get_me()
    print(f'\n로그인: {me.first_name} (@{me.username})')
    print('\n아래 한 줄 전체를 GitHub Secret "TG_SESSION"에 붙여넣으세요:\n')
    print(c.session.save())
