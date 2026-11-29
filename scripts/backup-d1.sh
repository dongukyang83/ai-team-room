#!/usr/bin/env bash
# 어전회의 AI 사무실 — D1 주간 백업 (원칙 8 · 영상 제11장)
#
# 사용법 (왕의 PC, wrangler 로그인된 상태에서):
#   bash scripts/backup-d1.sh
#
# 결과: backups/ai-team-room-YYYY-MM-DD.sql
#   - 이 파일엔 메시지 원문이 들어 있다. git 에 올리지 말고(.gitignore 됨),
#     Google Drive 등 본인만 보는 곳에 옮겨 보관한다.
#   - 복구 연습(한 번은 꼭): 새 D1 을 만들어 이 파일을 넣어 본다.
#       npx wrangler d1 create ai-team-room-restore-test
#       npx wrangler d1 execute ai-team-room-restore-test --remote --file=backups/<파일>.sql
#       (확인 후 테스트 DB 삭제 — 삭제는 왕 승인 항목)
set -euo pipefail
DB="${1:-ai-team-room}"
cd "$(dirname "$0")/.."
mkdir -p backups
OUT="backups/${DB}-$(date +%F).sql"
npx wrangler d1 export "$DB" --remote --output="$OUT"
echo "백업 완료: $OUT ($(wc -c < "$OUT") bytes)"
echo "다음: 이 파일을 Drive 에 옮기고, 4주보다 오래된 백업은 정리하세요."
