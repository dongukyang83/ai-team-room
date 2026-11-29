/**
 * 어전회의 AI 사무실 — 규칙 설정 (원칙-지침.md 5부 · 영상 제15~17장)
 *
 * 규칙의 원본은 personal-business-os 저장소의 규칙 레지스트리(ops/ontology/*.yaml) 한곳이다.
 *   - 이름·별칭·말머리·방별 말머리·CEO 전용 말머리·승인 경계 → registry.generated.js (자동 생성, 손으로 고치지 않음)
 *     다시 만들기: personal-business-os 에서
 *       python3 tools/export_court_config.py --out ../ai-team-room/registry.generated.js
 *   - 이 파일은 화면 꾸밈(이모지·색·한 줄 역할)과, 레지스트리를 서버가 쓰기 좋은 모양으로 바꾸는 일만 한다.
 * 서버(_worker.js)가 import 하고, 화면(index.html)은 로그인 뒤 GET /api/config 로 받는다.
 * (이 파일과 registry.generated.js 는 공개 주소로 열리지 않는다 — _worker.js 공개 허용 목록)
 */
import { REGISTRY } from './registry.generated.js';

// ---------- 화면 꾸밈 (규칙 아님) — 키는 레지스트리 id ----------
// 엔진(클로드·챗GPT…)은 PM 이 일마다 고르므로 역할 문구에 적지 않는다 (COURT.md 2장).
const LOOK = {
  king:         { emoji: '👑', color: '#ff6fa5', role: '방향 · 판단 · 최종 승인' },
  cbo:          { emoji: '🌸', color: '#f9a8d4', role: '브랜드 총괄 · 브랜드 결과물 검수' },
  mini:         { emoji: '📜', color: '#7bd88f', role: '도승지 · 접수 · 배정 · 전달 · 보고' },
  yeonguijeong: { emoji: '🏛', color: '#d9a7ff', role: '총괄 · 우선순위 · 결정문 초안' },
  jwauijeong:   { emoji: '📋', color: '#60a5fa', role: '일감 분배 · 완료 조건 · 일정' },
  uuijeong:     { emoji: '🔎', color: '#ffa94d', role: '대외 문서 · 정부과제 최종 검토' },
  daesasheon:   { emoji: '🎩', color: '#c7d2fe', role: '감찰 · 원문 대조 · 교차검수 · 반대 논리' },
  hojo:         { emoji: '💰', color: '#5ed6a8', role: '예산 · 정산 · 단가 · 증빙' },
  yejo:         { emoji: '🎨', color: '#a3e635', role: '홍보 · 조사 · 콘텐츠 · 카피' },
  gongjo:       { emoji: '🛠', color: '#fbbf24', role: '제작 · 코드 · 문서 · 그림 · 영상' },
  byeongjo:     { emoji: '🛡', color: '#94a3b8', role: '보안 · 감시 · 비밀값 점검' },
  hyeongjo:     { emoji: '⚖️', color: '#fca5a5', role: '세무 · 노무 · 법무 · 특허' },
  pm_mongsim:   { emoji: '🥐', color: '#fdba74', role: '몽심 프로젝트 PM' },
  pm_azq:       { emoji: '🧭', color: '#67e8f9', role: 'AZQ 프로젝트 PM' },
  pm_aibiome:   { emoji: '🌱', color: '#86efac', role: 'AIBIOME 프로젝트 PM' },
  pm_gov:       { emoji: '🏢', color: '#a5b4fc', role: '정부과제실 PM' },
};

// ---------- 레지스트리 → 서버용 ----------
const ALL = [...REGISTRY.people, ...REGISTRY.seats]; // 사람(CEO·CBO) 먼저, 그다음 신하

// 화면에 보이는 이름(label). 신하에 persona(사람 이름)가 있으면 "(이름)"을 역할에 붙인다.
export const KING = REGISTRY.king.label; // 'CEO'
export const SEATS = Object.fromEntries(
  ALL.map((x) => {
    const look = LOOK[x.id] || { emoji: x.label.slice(0, 1), color: '#8fb8ff', role: x.org || '참여자' };
    const role = look.role + (x.persona ? ` (${x.persona})` : '');
    return [x.label, { id: x.id, role, color: look.color, emoji: look.emoji, human: !!x.human }];
  })
);

// 별칭 → 화면 이름. 예: '왕'·'대표님' → 'CEO', '도승지' → '미니', '채온유' → '몽심 PM'
const ALIAS = new Map();
for (const x of ALL) {
  for (const w of [x.label, x.id, ...(x.aliases || [])]) ALIAS.set(normName(w), x.label);
}

// 이름 비교용 정리: 보이지 않는 문자 제거, 유니코드 정규화(NFC), 공백 없애기, 소문자
export function normName(s) {
  return String(s == null ? '' : s)
    .normalize('NFKC')
    .replace(/[­᠎​-‏‪-‮⁠-⁯﻿]/g, '')
    .replace(/\s+/g, '')
    .toLowerCase();
}

// 보낸 이름을 화면 이름으로 바꾼다. 목록에 없으면 null.
export function resolveName(name) {
  return ALIAS.get(normName(name)) || null;
}

// 사람(CEO·CBO) 이름인가 — 사람 열쇠(ROOM_KEY)로만 쓸 수 있다 (C-KING-SEAL)
export function isHumanName(name) {
  const label = resolveName(name);
  return !!(label && SEATS[label] && SEATS[label].human);
}

// 말머리
export const TAGS = REGISTRY.tags;
export const KING_ONLY_TAGS = REGISTRY.king_only_tags; // ['[승인]'] — 신하의 [결정]은 초안
export const ROOM_TAGS = REGISTRY.room_tags;

// court 한 안건의 최대 턴 수 (COURT.md 3장 7조 — 안내용, 서버가 세지는 않음)
export const COURT_MAX_TURNS = 6;

// 승인 경계 (actions.yaml 의 approval always·forbidden)
export const APPROVAL_REQUIRED = REGISTRY.guarded_actions.map(
  (a) => `${a.label} — ${a.approval === 'forbidden' ? 'AI 실행 금지, CEO 직접' : 'approve 방 [컨펌필요] → CEO [승인]'}`
);

export const RULES = REGISTRY.rules;
export const REGISTRY_UPDATED = REGISTRY.registry_updated;
