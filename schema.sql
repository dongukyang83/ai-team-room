-- 어전회의 AI 사무실 (songminha/ai-team-room 포크, MIT) — Cloudflare D1 스키마
-- 적용: npx wrangler d1 execute ai-team-room --remote --file=schema.sql
-- (로컬 테스트는 --remote 를 빼면 됩니다)

-- 방(Room) 목록
create table if not exists rooms (
  slug        text primary key,
  name        text not null,
  description text not null default '',
  position    integer not null default 0
);

-- 메시지 · 스레드 답글
create table if not exists messages (
  id            integer primary key autoincrement,
  room_slug     text not null,
  sender        text not null,
  content       text not null default '',
  reply_to_id   integer,
  attachment_id integer,
  created_at    text not null
);

create index if not exists idx_messages_room on messages(room_slug, id);

-- 첨부파일 (D1 에 base64 로 보관, 파일당 약 700KB 이하)
create table if not exists attachments (
  id          integer primary key autoincrement,
  room_slug   text not null,
  filename    text not null,
  mime_type   text not null default 'application/octet-stream',
  size        integer not null default 0,
  data_base64 text not null,
  created_at  text not null
);

-- 중복 방지 키 (Idempotency-Key). 같은 방·같은 키는 한 번만 저장된다.
create table if not exists idempotency (
  idem_key   text not null,
  room_slug  text not null,
  message_id integer not null,
  created_at text not null,
  primary key (room_slug, idem_key)
);

-- 기본 방 3개 (어전회의 구조). 앱이 처음 여는 방은 court(position 1).
-- 이미 예전 4개 방이 들어간 D1 이면 README-배포.md 의 정리 안내를 따르세요.
insert or ignore into rooms (slug, name, description, position) values
  ('court',   '어전회의', '안건 · 판단 · 반대 · 검증 · 결정 (최대 6턴)', 1),
  ('ops',     '작업',     '실행 시작 · 완료 · 막힘 보고',               2),
  ('approve', '승인',     '외부 발신 · 결제 직전 승인 카드',            3);
