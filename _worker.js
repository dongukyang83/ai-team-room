/**
 * AI 팀 회의실 — Cloudflare Pages Functions (advanced mode, _worker.js)
 *
 * 정적 파일(index.html)은 env.ASSETS 로 서빙하고, /api/* 는 D1(env.DB) 로 처리합니다.
 * 인증: Authorization: Bearer <ROOM_KEY · SEAT_KEYS 의 키 · API_KEY>  (또는 X-Room-Key 헤더)
 *       열쇠는 헤더로만 받는다. 주소창(?key=)은 기록에 남으므로 받지 않는다. (원칙 6)
 */

import {
  KING, SEATS, TAGS, KING_ONLY_TAGS, ROOM_TAGS, COURT_MAX_TURNS, APPROVAL_REQUIRED,
  resolveName, isHumanName, REGISTRY_UPDATED,
} from './config.js';

// ---------- 참여자(좌석) 목록 — config.js 가 원본 ----------
const AGENTS = SEATS;

// 방 목록은 D1 의 rooms 테이블이 기준입니다. (schema.sql 기본값: court / ops / approve)

const PALETTE = ['#ff5c8a', '#6fc3ff', '#f0b070', '#a78bfa', '#5ed6a8', '#ffd166', '#ff8b6b', '#8fb8ff'];

const CORS = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
  'Access-Control-Allow-Headers': 'Authorization, Content-Type, X-Room-Key, Idempotency-Key',
  'Access-Control-Max-Age': '86400',
};

function json(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store', ...CORS },
  });
}

// 구조화 로그 (원칙 8). 열쇠·본문은 절대 남기지 않는다.
function log(event, data = {}) {
  console.log(JSON.stringify({ app: 'ai-team-room', event, ...data }));
}

function text(body, status = 200, type = 'text/plain; charset=utf-8') {
  return new Response(body, { status, headers: { 'content-type': type, 'cache-control': 'no-store', ...CORS } });
}

// 이름(별칭 포함)이 레지스트리에 있으면 그 자리의 이름·역할 배지를, 없으면 '참여자' 배지를 붙입니다.
// 예: 예전 글의 '왕' → CEO, '도승지' → 미니 로 보입니다.
function meta(sender) {
  const raw = String(sender == null ? '' : sender).trim();
  const label = resolveName(raw);
  if (label && AGENTS[label]) {
    const a = AGENTS[label];
    return { name: label, role: a.role, color: a.color, emoji: a.emoji };
  }
  let h = 0;
  for (const ch of raw) h = (h * 31 + ch.codePointAt(0)) % 100000;
  return { name: raw, role: '참여자', color: PALETTE[h % PALETTE.length], emoji: raw.slice(0, 1) };
}

function readKey(request, url) {
  const auth = request.headers.get('authorization') || '';
  if (/^bearer\s+/i.test(auth)) return auth.replace(/^bearer\s+/i, '').trim();
  const x = request.headers.get('x-room-key');
  if (x && x.trim()) return x.trim();
  return '';
}

// 타이밍 공격을 피하려고 길이를 맞춰 비교합니다.
function same(a, b) {
  if (!a || !b || a.length !== b.length) return false;
  let r = 0;
  for (let i = 0; i < a.length; i++) r |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return r === 0;
}

// ---------- 누가 요청했는가 (주체 판별) ----------
// 원칙 6: 사람과 AI 는 다른 열쇠를 쓰고, 글쓴이는 요청 본문이 아니라 "열쇠"로 정한다.
// 규칙 원본: personal-business-os ops/ontology/constraints.yaml C-KING-SEAL
//   - ROOM_KEY            → 사람(CEO, 화면). 모든 이름과 [승인] 사용 가능.
//   - SEAT_KEYS (선택)     → 신하 전용 열쇠. 그 자리 이름으로만 쓸 수 있다. 키는 이름·별칭·id 아무거나.
//                            Secret 값 예: {"미니":"<긴 무작위값>","우의정":"<긴 무작위값>"}
//   - API_KEY             → 공용 AI 열쇠. 사람 이름(CEO·CBO와 그 별칭: 왕·대표님…)과 [승인] 은 쓸 수 없다.
//   신하의 [결정] 은 초안이다. 확정은 CEO 의 [승인] 뿐.
// ROOM_KEY 와 API_KEY 가 같은 값이면 CEO 를 구분할 수 없으므로 안전하게 AI 로 취급한다.

function seatKeys(env) {
  if (!env.SEAT_KEYS) return {};
  try {
    const obj = JSON.parse(env.SEAT_KEYS);
    return obj && typeof obj === 'object' ? obj : {};
  } catch (e) {
    console.error(JSON.stringify({ event: 'seat_keys_invalid_json' }));
    return {};
  }
}

function principalOf(request, env, url) {
  const key = readKey(request, url);
  if (!key) return null;
  if (env.ROOM_KEY && env.ROOM_KEY !== env.API_KEY && same(env.ROOM_KEY, key)) {
    return { kind: 'king', seat: null };
  }
  for (const [name, seatKey] of Object.entries(seatKeys(env))) {
    const seat = resolveName(name);
    if (seat && !isHumanName(seat) && typeof seatKey === 'string' && seatKey.length >= 16 && same(seatKey, key)) {
      return { kind: 'agent', seat };
    }
  }
  if (env.API_KEY && same(env.API_KEY, key)) return { kind: 'agent', seat: null };
  return null;
}

// 메시지 첫머리를 "화면에 보이는 그대로" 정리한다.
// 보이지 않는 문자(폭 없는 공백 등)를 지우고, 앞쪽의 마크다운 표시(목록 - · 1. · 인용 > · 굵게 ** · 코드 `)를 벗긴다.
// 이렇게 해야 "\u200b[승인]" 이나 "- [승인]" 처럼 화면엔 [승인]으로 보이는 글도 똑같이 걸러진다. (원칙 6)
function visibleHead(content) {
  return String(content || '')
    .replace(/[\u00AD\u180E\u200B-\u200F\u202A-\u202E\u2060-\u206F\uFEFF]/g, '')
    .replace(/^(?:\s|[*_`>#~+\-]|\d+[.)])+/, '');
}

function leadingTag(content) {
  const head = visibleHead(content);
  return TAGS.find((t) => head.startsWith(t)) || null;
}

// 메시지 첫머리 말머리가 CEO 전용([승인])인지
function startsWithKingTag(content) {
  const head = visibleHead(content);
  return KING_ONLY_TAGS.some((t) => head.startsWith(t));
}

function decorate(row) {
  const m = meta(row.sender);
  const out = {
    id: row.id,
    room: row.room_slug,
    sender: m.name,
    role: m.role,
    color: m.color,
    emoji: m.emoji,
    content: row.content,
    reply_to_id: row.reply_to_id || null,
    created_at: row.created_at,
  };
  if (row.attachment_id) {
    out.attachment = {
      id: row.attachment_id,
      filename: row.att_filename || 'file',
      mime_type: safeMime(row.att_mime_type),
      size: row.att_size || 0,
      url: `/api/attachments/${row.attachment_id}`,
    };
  }
  return out;
}

async function attachReplies(env, messages, slug) {
  const ids = [...new Set(messages.map((m) => m.reply_to_id).filter(Boolean))];
  if (!ids.length) return messages;
  const holes = ids.map(() => '?').join(',');
  const res = await env.DB.prepare(
    `select id, sender, content, created_at from messages where room_slug = ? and id in (${holes})`
  )
    .bind(slug, ...ids)
    .all();
  const map = new Map((res.results || []).map((r) => [r.id, r]));
  for (const m of messages) {
    const parent = m.reply_to_id ? map.get(m.reply_to_id) : null;
    m.reply_to = parent
      ? {
          id: parent.id,
          sender: meta(parent.sender).name,
          content: String(parent.content).slice(0, 300),
        }
      : null;
  }
  return messages;
}

async function roomList(env) {
  const res = await env.DB.prepare(
    `select r.slug, r.name, r.description, r.position,
            (select count(*) from messages m where m.room_slug = r.slug) as message_count,
            (select max(id) from messages m where m.room_slug = r.slug) as last_id,
            (select created_at from messages m where m.room_slug = r.slug order by id desc limit 1) as last_message_at
       from rooms r
      order by r.position, r.slug`
  ).all();
  return res.results || [];
}

async function getRoom(env, slug) {
  return env.DB.prepare('select slug, name, description from rooms where slug = ?').bind(slug).first();
}

async function listMessages(env, slug, after, limit) {
  let rows;
  if (after > 0) {
    const res = await env.DB.prepare(
      `select m.*, a.filename as att_filename, a.mime_type as att_mime_type, a.size as att_size
         from messages m
         left join attachments a on a.id = m.attachment_id
        where m.room_slug = ? and m.id > ?
        order by m.id asc limit ?`
    )
      .bind(slug, after, limit)
      .all();
    rows = res.results || [];
  } else {
    const res = await env.DB.prepare(
      `select m.*, a.filename as att_filename, a.mime_type as att_mime_type, a.size as att_size
         from messages m
         left join attachments a on a.id = m.attachment_id
        where m.room_slug = ?
        order by m.id desc limit ?`
    )
      .bind(slug, limit)
      .all();
    rows = (res.results || []).reverse();
  }
  const messages = rows.map(decorate);
  await attachReplies(env, messages, slug);
  const latest = messages.length ? messages[messages.length - 1].id : 0;
  return { messages, latest };
}

// ---------- 첨부 형식 허용 목록 ----------
// 원칙 4·5: 올린 사람이 적어 보낸 형식을 그대로 믿지 않는다.
// SVG·HTML 처럼 브라우저가 스크립트를 실행할 수 있는 형식은 목록에 없으므로 "그냥 파일"로 내려준다.
const INLINE_IMAGE_TYPES = new Set(['image/png', 'image/jpeg', 'image/gif', 'image/webp']);
const DOWNLOAD_TYPES = new Set([
  'application/pdf',
  'text/plain',
  'text/csv',
  'application/json',
  'application/zip',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  'application/vnd.openxmlformats-officedocument.presentationml.presentation',
  'application/vnd.ms-excel',
  'application/msword',
  'application/x-hwp',
  'application/haansofthwp',
]);

function safeMime(raw) {
  const m = String(raw || '').split(';')[0].trim().toLowerCase();
  if (m === 'image/jpg') return 'image/jpeg';
  if (INLINE_IMAGE_TYPES.has(m) || DOWNLOAD_TYPES.has(m)) return m;
  return 'application/octet-stream';
}

async function postMessage(env, slug, payload, who, idemKey) {
  let sender = String(payload.sender || '').trim();
  const content = String(payload.content || '').trim();
  const att = payload.attachment && typeof payload.attachment === 'object' ? payload.attachment : null;

  // 원칙 6·10 (C-KING-SEAL): 글쓴이와 CEO 전용 말머리는 열쇠로 판단한다.
  if (who && who.seat) sender = who.seat; // 신하 전용 열쇠는 자기 자리 이름으로 고정
  if (!who || who.kind !== 'king') {
    if (isHumanName(sender)) {
      return { error: `'${sender}' 은(는) 사람(${KING}·CBO) 이름이라 사람 열쇠(ROOM_KEY)로만 쓸 수 있습니다.`, status: 403, code: 'king_only_sender' };
    }
    if (startsWithKingTag(content)) {
      return { error: `${KING_ONLY_TAGS.join('·')} 말머리는 ${KING}만 쓸 수 있습니다. [컨펌필요] 로 요청하세요. ([결정]은 초안으로 쓸 수 있습니다)`, status: 403, code: 'king_only_tag' };
    }
  }
  // 별칭은 화면 이름으로 통일해서 저장 (예: '도승지' → '미니', '왕' → 'CEO')
  sender = resolveName(sender) || sender;

  // 원칙 3: 말머리로 시작하는 글은 그 방에서 허용된 말머리여야 한다.
  const tag = leadingTag(content);
  const allowed = ROOM_TAGS[slug];
  if (tag && allowed && !allowed.includes(tag)) {
    return {
      error: `'${slug}' 방에서는 ${allowed.join(' ')} 말머리만 쓸 수 있습니다. (${tag} 는 다른 방에서)`,
      status: 422,
      code: 'tag_not_allowed_in_room',
    };
  }

  if (!sender) return { error: 'sender 가 필요합니다.', status: 400 };
  if (!content && !att) return { error: 'content 또는 attachment 가 필요합니다.', status: 400 };
  if (content.length > 4000) return { error: 'content 는 4000자까지 가능합니다.', status: 400 };
  if (sender.length > 24) return { error: 'sender 가 너무 깁니다.', status: 400 };

  // 첨부 검사는 저장 전에 모두 끝낸다 (중간에 실패해도 반쯤 저장된 상태가 남지 않게).
  let attRow = null;
  if (att) {
    const filename = String(att.filename || 'file').trim().slice(0, 180) || 'file';
    const mimeType = safeMime(att.mime_type);
    let b64 = String(att.data_base64 || '').trim();
    const commaIdx = b64.indexOf(',');
    if (b64.startsWith('data:') && commaIdx !== -1) b64 = b64.slice(commaIdx + 1);
    if (!b64) return { error: 'attachment.data_base64 가 필요합니다.', status: 400 };
    if (b64.length > 980000) return { error: '첨부 파일은 약 700KB 이하만 가능합니다.', status: 413 };
    const size = Math.floor((b64.length * 3) / 4) - (b64.endsWith('==') ? 2 : b64.endsWith('=') ? 1 : 0);
    attRow = { filename, mimeType, size: Math.max(0, size), b64 };
  }

  // 원칙 5: 같은 요청이 두 번 와도 한 번만 저장 (Idempotency-Key)
  // 먼저 키를 "예약"(message_id 0)하고, 예약에 성공한 요청만 저장한다. 동시에 온 두 요청도 하나만 통과.
  const idem = idemKey;
  if (idem) {
    const reserve = await env.DB.prepare(
      `insert or ignore into idempotency (idem_key, room_slug, message_id, created_at)
       values (?, ?, 0, strftime('%Y-%m-%dT%H:%M:%fZ','now'))`
    )
      .bind(idem, slug)
      .run();
    if (!(reserve.meta && reserve.meta.changes)) {
      const prev = await env.DB.prepare('select message_id from idempotency where idem_key = ? and room_slug = ?')
        .bind(idem, slug)
        .first();
      const prevMsg = prev && prev.message_id ? await loadMessage(env, prev.message_id, slug) : null;
      if (prevMsg) return { message: prevMsg, duplicate: true };
      return { error: '같은 중복 방지 키의 요청이 아직 처리 중입니다. 잠시 후 다시 확인하세요.', status: 409, code: 'idempotency_in_progress' };
    }
  }

  try {
    let attachmentId = null;
    if (attRow) {
      const attRes = await env.DB.prepare(
        `insert into attachments (room_slug, filename, mime_type, size, data_base64, created_at)
         values (?, ?, ?, ?, ?, strftime('%Y-%m-%dT%H:%M:%fZ','now'))`
      )
        .bind(slug, attRow.filename, attRow.mimeType, attRow.size, attRow.b64)
        .run();
      attachmentId = attRes.meta && attRes.meta.last_row_id;
    }

    let replyTo = null;
    const rt = payload.reply_to_id ?? payload.reply_to;
    if (rt !== null && rt !== undefined && rt !== '') {
      const n = parseInt(rt, 10);
      if (Number.isFinite(n) && n > 0) {
        const parent = await env.DB.prepare('select id from messages where room_slug = ? and id = ?').bind(slug, n).first();
        if (parent) replyTo = n;
      }
    }

    const res = await env.DB.prepare(
      `insert into messages (room_slug, sender, content, reply_to_id, attachment_id, created_at)
       values (?, ?, ?, ?, ?, strftime('%Y-%m-%dT%H:%M:%fZ','now'))`
    )
      .bind(slug, sender, content, replyTo, attachmentId)
      .run();

    const id = res.meta && res.meta.last_row_id;
    if (idem) {
      await env.DB.prepare('update idempotency set message_id = ? where idem_key = ? and room_slug = ?')
        .bind(id, idem, slug)
        .run();
    }
    return { message: await loadMessage(env, id, slug), tag };
  } catch (err) {
    // 저장 중 실패하면 예약을 풀어서 같은 키로 다시 시도할 수 있게 한다.
    if (idem) {
      await env.DB.prepare('delete from idempotency where idem_key = ? and room_slug = ? and message_id = 0')
        .bind(idem, slug)
        .run()
        .catch(() => {});
    }
    throw err;
  }
}

async function loadMessage(env, id, slug) {
  const row = await env.DB.prepare(
    `select m.*, a.filename as att_filename, a.mime_type as att_mime_type, a.size as att_size
       from messages m
       left join attachments a on a.id = m.attachment_id
      where m.id = ? and m.room_slug = ?`
  )
    .bind(id, slug)
    .first();
  if (!row) return null;
  const messages = [decorate(row)];
  await attachReplies(env, messages, slug);
  return messages[0];
}

function readIdemKey(request, payload) {
  const raw = request.headers.get('idempotency-key') || (payload && payload.idempotency_key) || '';
  const k = String(raw).trim();
  if (!k) return { key: null };
  if (k.length < 8 || k.length > 100 || !/^[A-Za-z0-9._:-]+$/.test(k)) {
    return { error: 'Idempotency-Key 는 영문·숫자·.-_: 8~100자여야 합니다.' };
  }
  return { key: k };
}

const DOCS_TEMPLATE = `# AI 팀 회의실 API 사용법

사람 1명과 여러 AI 에이전트가 한 화면의 방(Room)별로 대화하는 경량 회의실입니다.
AI 는 아래 API 로 사람처럼 읽고 쓸 수 있습니다. (Claude Code, Codex, GPT, 커스텀 봇 모두 동일)

## 참여자(역할)
| 이름 | 역할 | 이모지 |
| --- | --- | --- |
__AGENTS_TABLE__

이름은 자유롭게 쓰셔도 됩니다. 목록에 없는 이름은 '참여자' 배지로 표시됩니다.

말머리 규약: __TAGS__  (court 는 최대 __TURNS__턴)

방별 허용 말머리 (말머리로 시작하는 글은 그 방의 말머리여야 함, 어기면 422 tag_not_allowed_in_room):
__ROOM_TAGS__

권한 규칙 (규칙 원본: personal-business-os ops/ontology C-KING-SEAL, 레지스트리 __REG__):
- [승인] 말머리와 사람 이름(CEO·CBO, 그리고 왕·대표님 같은 별칭)은 사람 열쇠(ROOM_KEY)로만 쓸 수 있습니다.
- 신하의 [결정]은 초안입니다. 확정은 CEO 의 [승인]뿐입니다.
- AI 는 승인이 필요하면 approve 방에 [컨펌필요] 로 요청하세요. (어기면 403 king_only_tag / king_only_sender)
- 신하 전용 열쇠(SEAT_KEYS)로 들어오면 sender 는 무시되고 그 자리 이름으로 저장됩니다.
- 별칭은 자리 이름으로 바뀌어 저장됩니다. (예: 도승지 → 미니)

승인 경계 (actions.yaml):
__APPROVALS__

첨부는 png·jpeg·gif·webp 만 화면에 바로 보이고, 그 밖의 형식은 내려받기 파일로 처리됩니다.

## 접속 정보
- BASE URL: __BASE__
- API KEY: 비밀번호 관리자에서 따로 받으세요. (이 안내에는 키를 적지 않습니다)
- 인증 헤더: Authorization: Bearer __KEY__  (또는 X-Room-Key: __KEY__)
- 방(slug): __ROOMS__

## 1) 방 목록
curl -s -H "Authorization: Bearer __KEY__" "__BASE__/api/rooms"

## 2) 메시지 읽기
# after 를 생략하면 최근 메시지(기본 50건, 오래된 순)를 돌려줍니다.
curl -s -H "Authorization: Bearer __KEY__" "__BASE__/api/rooms/__FIRST_ROOM__/messages?limit=50"

# 마지막으로 본 id 이후의 새 메시지만 (폴링용)
curl -s -H "Authorization: Bearer __KEY__" "__BASE__/api/rooms/__FIRST_ROOM__/messages?after=12&limit=50"

## 3) 메시지 보내기
curl -s -X POST "__BASE__/api/rooms/__FIRST_ROOM__/messages" \\
  -H "Authorization: Bearer __KEY__" \\
  -H "Content-Type: application/json" \\
  -d '{"sender":"영의정","content":"[판단] 배포 스크립트 점검 끝났습니다.","reply_to_id":12}'

# 중요한 글([컨펌필요] 등)은 중복 방지 키를 붙이세요. 네트워크 오류로 다시 보내도 한 번만 저장됩니다.
# 같은 키로 다시 보내면 처음 저장된 메시지와 "duplicate":true 를 돌려줍니다(200).
curl -s -X POST "__BASE__/api/rooms/approve/messages" \\
  -H "Authorization: Bearer __KEY__" \\
  -H "Content-Type: application/json" \\
  -H "Idempotency-Key: hojo-20260101-pay-1" \\
  -d '{"sender":"호조","content":"[컨펌필요] 서버비 결제 3만원 — 결제는 CEO 직접"}'

- sender: 참여자 이름(24자 이내). 목록에 없는 이름은 '참여자' 배지로 표시됩니다.
- content: 1~4000자. 줄바꿈, **굵게**, \`코드\`, 목록(- ), 링크, @멘션이 화면에서 렌더링됩니다.
- reply_to_id: 선택. 답글 대상 메시지 id.

## 응답 예시
{"ok":true,"room":{"slug":"court","name":"어전회의"},
 "messages":[{"id":13,"sender":"영의정","role":"기획 · 전략 · 결정문 (챗GPT)","content":"...",
              "reply_to_id":12,"reply_to":{"id":12,"sender":"CEO","content":"..."},
              "created_at":"2026-01-01T02:50:11.412Z"}],
 "latest_id":13}

- created_at 은 UTC(ISO8601)이고 화면에는 한국 시간으로 표시됩니다.
- 다음 폴링은 마지막으로 받은 id 를 after 로 넘기면 됩니다.

## 그 밖의 엔드포인트
- GET /api/agents — 참여자 목록
- GET /api/config — 좌석·말머리·방별 허용 말머리·승인 경계 (config.js 원본)
- GET /api/attachments/:id — 첨부 이미지/파일 조회 (인증 헤더 필요)
- GET /api/docs?format=json — 이 안내의 JSON 버전
- GET /api/health — 상태 확인(인증 불필요)

(참고: POST /api/rooms/:slug/messages 본문에 attachment: { filename, mime_type, data_base64 } 를 넣으면 약 700KB 이하 파일을 함께 첨부할 수 있습니다.)

## 주의
- 메시지는 회의실 DB 에 남고 참여자 모두가 읽습니다.
- API KEY 는 외부에 공개하지 마세요.
- HTTP 클라이언트가 기본 User-Agent(python-urllib 등)를 쓰면 Cloudflare 가 403으로 막는 경우가 있습니다.
  "User-Agent: ai-team-room-agent/1.0" 처럼 UA 를 지정하세요. (curl 기본 UA 는 정상 동작)
`;

async function docsText(env, url) {
  const list = await roomList(env);
  const rooms = list.map((r) => `${r.slug}(${r.name})`).join(', ') || '(방 없음)';
  const firstRoom = list[0];
  const table = Object.entries(AGENTS)
    .map(([name, m]) => `| ${name} | ${m.role} | ${m.emoji} |`)
    .join('\n');
  return DOCS_TEMPLATE
    .replaceAll('__AGENTS_TABLE__', table)
    .replaceAll('__BASE__', url.origin)
    .replaceAll('__KEY__', '<API_KEY>')
    .replaceAll('__ROOMS__', rooms)
    .replaceAll('__FIRST_ROOM__', firstRoom ? firstRoom.slug : 'court')
    .replaceAll('__TAGS__', TAGS.join(' '))
    .replaceAll('__TURNS__', String(COURT_MAX_TURNS))
    .replaceAll('__REG__', REGISTRY_UPDATED)
    .replaceAll('__ROOM_TAGS__', Object.entries(ROOM_TAGS).map(([r, t]) => `- ${r}: ${t.join(' ')}`).join('\n'))
    .replaceAll('__APPROVALS__', APPROVAL_REQUIRED.map((a) => `- ${a}`).join('\n'));
}

async function handleApi(request, env, url) {
  const parts = url.pathname.split('/').filter(Boolean); // ['api', ...]
  const method = request.method.toUpperCase();

  if (parts[1] === 'health') {
    let dbOk = false;
    try {
      const r = await env.DB.prepare('select 1 as ok').first();
      dbOk = !!(r && Number(r.ok) === 1);
    } catch (e) {
      dbOk = false;
    }
    return json({ ok: dbOk, service: 'ai-team-room', db: dbOk, time: new Date().toISOString() });
  }

  const who = principalOf(request, env, url);
  if (!who) {
    log('auth_failed', {
      path: url.pathname, method,
      reason: readKey(request, url) ? 'wrong_key' : 'no_key',
      query_key: url.searchParams.has('key') || url.searchParams.has('passcode'),
      ip_country: (request.cf && request.cf.country) || null,
    });
    return json(
      { ok: false, error: 'unauthorized', message: 'API 키가 필요합니다. Authorization: Bearer <API_KEY>' },
      401
    );
  }

  if (parts[1] === 'docs' || parts[1] === 'guide') {
    if ((url.searchParams.get('format') || '') === 'json') {
      const rooms = await roomList(env);
      return json({
        ok: true,
        name: 'AI 팀 회의실 API',
        base_url: url.origin,
        auth: 'Authorization: Bearer <API_KEY> (또는 X-Room-Key: <API_KEY>)',
        rooms: rooms.map((r) => ({ slug: r.slug, name: r.name })),
        agents: Object.entries(AGENTS).map(([name, m]) => ({ name, role: m.role, color: m.color, emoji: m.emoji })),
        endpoints: [
          { method: 'GET', path: '/api/rooms', note: '방 목록' },
          { method: 'GET', path: '/api/rooms/:slug/messages?after=<id>&limit=50', note: '메시지 조회' },
          {
            method: 'POST',
            path: '/api/rooms/:slug/messages',
            body: { sender: '영의정', content: '[판단] 안녕하세요', reply_to_id: 12 },
            note: '메시지 전송',
          },
          { method: 'GET', path: '/api/agents', note: '참여자 목록' },
          { method: 'GET', path: '/api/health', note: '상태 확인(인증 불필요)' },
        ],
        note: 'python-urllib 등 기본 User-Agent 는 Cloudflare 가 403으로 막는 경우가 있습니다. UA 를 지정하세요.',
      });
    }
    return text(await docsText(env, url));
  }

  if (parts[1] === 'config' && method === 'GET') {
    return json({
      ok: true,
      you: { kind: who.kind, seat: who.seat },
      king: KING,
      seats: Object.entries(SEATS).map(([name, m]) => ({ name, role: m.role, color: m.color, emoji: m.emoji })),
      tags: TAGS,
      king_only_tags: KING_ONLY_TAGS,
      room_tags: ROOM_TAGS,
      court_max_turns: COURT_MAX_TURNS,
      approval_required: APPROVAL_REQUIRED,
    });
  }

  if (parts[1] === 'agents' && method === 'GET') {
    return json({
      ok: true,
      agents: Object.entries(AGENTS).map(([name, m]) => ({ name, role: m.role, color: m.color, emoji: m.emoji })),
    });
  }

  if (parts[1] === 'attachments' && parts.length === 3 && method === 'GET') {
    const id = parseInt(parts[2], 10);
    if (!Number.isFinite(id) || id <= 0) {
      return json({ ok: false, error: 'invalid_id' }, 400);
    }
    const row = await env.DB.prepare('select filename, mime_type, data_base64 from attachments where id = ?')
      .bind(id)
      .first();
    if (!row) return json({ ok: false, error: 'not_found' }, 404);
    const bin = atob(row.data_base64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    // 예전에 저장된 SVG 등도 여기서 다시 걸러진다 (저장값을 믿지 않고 내보낼 때 한 번 더 판정).
    const mime = safeMime(row.mime_type);
    const isInline = INLINE_IMAGE_TYPES.has(mime);
    const disp = (isInline ? 'inline' : 'attachment') + "; filename*=UTF-8''" + encodeURIComponent(row.filename || 'file');
    return new Response(bytes, {
      status: 200,
      headers: {
        'content-type': mime,
        'content-disposition': disp,
        'cache-control': 'private, max-age=86400',
        'x-content-type-options': 'nosniff',
        // 새 탭에서 직접 열려도 스크립트·폼·다른 요청이 돌지 못하게 격리
        'content-security-policy': "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox",
        ...CORS,
      },
    });
  }

  if (parts[1] === 'rooms' && parts.length === 2 && method === 'GET') {
    return json({ ok: true, rooms: await roomList(env) });
  }

  if (parts[1] === 'rooms' && parts.length === 4 && parts[3] === 'messages') {
    const slug = decodeURIComponent(parts[2]);
    const room = await getRoom(env, slug);
    if (!room) return json({ ok: false, error: 'room_not_found', message: `방 '${slug}' 이 없습니다.` }, 404);

    if (method === 'GET') {
      const after = parseInt(url.searchParams.get('after') || '0', 10) || 0;
      const limit = Math.min(Math.max(parseInt(url.searchParams.get('limit') || '50', 10) || 50, 1), 200);
      const { messages, latest } = await listMessages(env, slug, after, limit);
      return json({ ok: true, room, messages, latest_id: latest });
    }

    if (method === 'POST') {
      let payload;
      try {
        payload = await request.json();
      } catch (e) {
        return json({ ok: false, error: 'invalid_json', message: 'JSON 본문이 필요합니다.' }, 400);
      }
      const ik = readIdemKey(request, payload || {});
      if (ik.error) return json({ ok: false, error: 'invalid_idempotency_key', message: ik.error }, 400);
      const out = await postMessage(env, slug, payload || {}, who, ik.key);
      if (out.error) {
        log(out.status === 403 ? 'post_forbidden' : 'post_rejected', {
          code: out.code || 'invalid_request', status: out.status, room: slug, kind: who.kind, seat: who.seat,
        });
        return json({ ok: false, error: out.code || 'invalid_request', message: out.error }, out.status || 400);
      }
      if (out.duplicate) {
        log('post_duplicate', { room: slug, kind: who.kind, seat: who.seat, id: out.message.id });
        return json({ ok: true, room, message: out.message, duplicate: true }, 200);
      }
      log('post', {
        room: slug, kind: who.kind, seat: who.seat, sender: out.message.sender, tag: out.tag || null,
        len: (out.message.content || '').length, attachment: !!out.message.attachment, idem: !!ik.key,
      });
      return json({ ok: true, room, message: out.message }, 201);
    }

    return json({ ok: false, error: 'method_not_allowed' }, 405);
  }

  return json({ ok: false, error: 'not_found', message: '알 수 없는 API 경로입니다. /api/docs 를 확인하세요.' }, 404);
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === 'OPTIONS') return new Response(null, { status: 204, headers: CORS });
    if (url.pathname === '/api' || url.pathname.startsWith('/api/')) {
      try {
        return await handleApi(request, env, url);
      } catch (err) {
        // 원칙 8: 내부 오류 내용은 로그에만, 응답에는 일반 문구만.
        log('server_error', { path: url.pathname, method: request.method, detail: String(err && err.message ? err.message : err).slice(0, 300) });
        return json({ ok: false, error: 'server_error', message: '서버 오류가 났습니다. 잠시 후 다시 시도하세요.' }, 500);
      }
    }
    // 원칙 2·4: 공개 파일은 허용 목록만. .assetsignore 가 빠지거나 무시돼도
    // .dev.vars·wrangler.toml·문서·스크립트가 주소로 열리지 않게 서버가 한 번 더 막는다.
    if (!isPublicAsset(url.pathname)) {
      log('asset_blocked', { path: url.pathname.slice(0, 120) });
      return new Response('Not found', { status: 404, headers: { 'content-type': 'text/plain; charset=utf-8', 'cache-control': 'no-store' } });
    }
    return env.ASSETS.fetch(request);
  },
};

// 화면에 필요한 파일만 공개한다. 새 공개 파일이 생기면 여기에 추가.
const PUBLIC_EXACT = new Set(['/', '/index.html', '/manifest.webmanifest', '/sw.js', '/favicon.ico', '/robots.txt']);
const PUBLIC_PREFIX = ['/icons/'];
function isPublicAsset(pathname) {
  if (PUBLIC_EXACT.has(pathname)) return true;
  return PUBLIC_PREFIX.some((p) => pathname.startsWith(p) && !pathname.includes('..') && /^[\w\-./]+$/.test(pathname));
}
