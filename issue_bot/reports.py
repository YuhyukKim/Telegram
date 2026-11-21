"""텔레그램 채팅 폴더 → 종목별 증권사 리포트(PDF) 수집 — Even Research
issue_bot의 로그인(issue.session)과 ..\\.env(TG_API_ID, TG_API_HASH)를 그대로 쓴다. 새 키·새 로그인이 필요 없다.

사용:
  py reports.py 넷플릭스 Netflix NFLX      텔레그램 "분석용" 폴더의 채널에서만 검색
옵션:
  --days 180   최근 며칠치를 볼지(기본 180)
  --max 60     최대 파일 수(기본 60, 최신순)
  --maxmb 40   이 크기(MB)를 넘는 파일은 건너뜀
  --scan       검색에 안 잡히는 경우를 위해 최근 문서의 파일명·본문을 직접 대조(느림)
- 검색 폴더는 "분석용"으로 고정한다(issue_bot의 "수집용" 폴더와 config.json은 쓰지 않는다).
- 읽기 전용: 폴더·메시지 조회와 파일 내려받기만 한다. 메시지 전송, 채널 가입·탈퇴, 읽음 처리는 하지 않는다.
- issue_bot 자동 실행 시각(07·10·13·16·19·22시 정각 전후 몇 분)에는 돌리지 않는다(같은 로그인 파일을 쓴다).
- 결과: reports/<첫 키워드>/ 에 PDF와 index.csv(채널, 날짜, 파일, 크기, 본문 요약, 링크)
"""
import os, sys, re, csv, asyncio, argparse, sqlite3, datetime as dt

for _s in (sys.stdout, sys.stderr):
    try: _s.reconfigure(encoding="utf-8")
    except Exception: pass

import issue                                   # 같은 폴더의 issue.py: _client, _get_filters, _title, CFG 재사용
from telethon import types

HERE = os.path.dirname(os.path.abspath(__file__))
REPORT_FOLDER = "분석용"                      # 리포트 검색에 쓰는 텔레그램 폴더(고정)


def safe(s, n=80):
    return re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", s or "").strip(" ._")[:n]


def is_pdf(m):
    f = getattr(m, "file", None)
    if not f: return False
    return (f.mime_type or "") == "application/pdf" or (f.name or "").lower().endswith(".pdf")


async def run(args):
    folder_name = REPORT_FOLDER
    async with issue._client() as c:
        filters = await issue._get_filters(c)
        cand = [f for f in filters if (issue._title(f) or "").strip() == folder_name]
        if len(cand) != 1:
            sys.exit(f'폴더 "{folder_name}"를 하나로 정하지 못했습니다. 현재 폴더: {[issue._title(f) for f in filters]}')
        target = cand[0]
        peers, seen = [], set()
        for p in list(getattr(target, "pinned_peers", None) or []) + list(getattr(target, "include_peers", None) or []):
            key = getattr(p, "channel_id", None) or getattr(p, "chat_id", None) or getattr(p, "user_id", None)
            if key not in seen:
                seen.add(key); peers.append(p)
        if not peers:
            sys.exit("이 폴더에는 직접 지정된 채널이 없습니다(유형으로만 묶인 폴더).")

        cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=args.days)
        kws = [k.lower() for k in args.keywords]
        found, n_ch = {}, 0
        print(f'폴더 "{issue._title(target)}" {len(peers)}곳에서 {args.keywords} 검색(최근 {args.days}일)', flush=True)
        for p in peers:
            try:
                ent = await c.get_entity(p)
            except Exception as e:
                print(f"  건너뜀(조회 실패): {type(e).__name__}", flush=True); continue
            if not isinstance(ent, types.Channel):
                continue                       # 개인 대화·소그룹은 제외
            n_ch += 1
            before = len(found)
            try:
                for kw in args.keywords:
                    async for m in c.iter_messages(ent, search=kw, filter=types.InputMessagesFilterDocument, limit=200):
                        if m.date < cutoff: break
                        if is_pdf(m): found[(ent.id, m.id)] = (m, ent)
                if args.scan:
                    async for m in c.iter_messages(ent, filter=types.InputMessagesFilterDocument, limit=3000):
                        if m.date < cutoff: break
                        if not is_pdf(m): continue
                        text = ((m.file.name or "") + " " + (m.message or "")).lower()
                        if any(k in text for k in kws): found[(ent.id, m.id)] = (m, ent)
            except Exception as e:
                print(f"  {ent.title}: 검색 실패({type(e).__name__})", flush=True); continue
            if len(found) > before:
                print(f"  {ent.title}: {len(found) - before}건", flush=True)
            await asyncio.sleep(0.7)

        items = sorted(found.values(), key=lambda x: x[0].date, reverse=True)[: args.max]
        out = os.path.join(HERE, "reports", safe(args.keywords[0]))
        os.makedirs(out, exist_ok=True)
        rows, new, skipped = [], 0, 0
        for m, ent in items:
            size = m.file.size or 0
            if size > args.maxmb * 1024 * 1024:
                skipped += 1; continue
            fn = f"{m.date:%Y%m%d}_{safe(ent.title, 30)}_{safe(m.file.name or str(m.id), 90)}"
            if not fn.lower().endswith(".pdf"): fn += ".pdf"
            path = os.path.join(out, fn)
            if not os.path.exists(path):
                await c.download_media(m, file=path); new += 1
                await asyncio.sleep(0.3)
            user = getattr(ent, "username", None)
            link = f"https://t.me/{user}/{m.id}" if user else f"https://t.me/c/{ent.id}/{m.id}"
            rows.append([ent.title, f"{m.date:%Y-%m-%d}", fn, round(size / 1024),
                         re.sub(r"\s+", " ", m.message or "")[:200], link])
        with open(os.path.join(out, "index.csv"), "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f); w.writerow(["channel", "date", "file", "kb", "caption", "link"]); w.writerows(rows)
        print(f"완료: 채널 {n_ch}곳, {len(rows)}건(새로 받은 파일 {new}건, 크기 초과 {skipped}건) → {out}", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="텔레그램 폴더에서 종목 리포트 PDF 수집(읽기 전용, issue_bot 로그인 재사용)")
    ap.add_argument("keywords", nargs="+")
    ap.add_argument("--scan", action="store_true")
    ap.add_argument("--days", type=int, default=180); ap.add_argument("--max", type=int, default=60)
    ap.add_argument("--maxmb", type=int, default=40)
    try:
        asyncio.run(run(ap.parse_args()))
    except sqlite3.OperationalError:
        sys.exit("로그인 파일(issue.session)이 사용 중입니다. issue_bot 실행이 끝난 뒤 다시 돌려 주세요.")
