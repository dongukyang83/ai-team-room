// ⚠️ 자동 생성 파일 — 손으로 고치지 마세요.
// 원본: personal-business-os ops/ontology/*.yaml (규칙 레지스트리)
// 다시 만들기: python3 tools/export_court_config.py --out <이 파일 경로>
export const REGISTRY = {
  "source": "personal-business-os ops/ontology (tools/export_court_config.py)",
  "registry_updated": "2026-11-29",
  "king": {
    "id": "king",
    "label": "CEO"
  },
  "people": [
    {
      "id": "king",
      "label": "CEO",
      "aliases": [
        "대표님",
        "동욱 님",
        "왕",
        "전하",
        "주상",
        "동욱님",
        "양동욱 대표"
      ],
      "human": true
    },
    {
      "id": "cbo",
      "label": "CBO",
      "aliases": [
        "와이프분",
        "브랜드 총괄",
        "사모님"
      ],
      "human": true
    }
  ],
  "seats": [
    {
      "id": "mini",
      "label": "미니",
      "title": "도승지",
      "org": "승정원",
      "persona": "",
      "aliases": [
        "도승지",
        "doseungji",
        "승정원",
        "접수기",
        "배정관"
      ],
      "human": false
    },
    {
      "id": "yeonguijeong",
      "label": "영의정",
      "title": "",
      "org": "의정부",
      "persona": "",
      "aliases": [
        "총괄",
        "chonggwal",
        "순찰관",
        "총괄 순찰"
      ],
      "human": false
    },
    {
      "id": "jwauijeong",
      "label": "좌의정",
      "title": "",
      "org": "의정부",
      "persona": "",
      "aliases": [
        "일감 분배"
      ],
      "human": false
    },
    {
      "id": "uuijeong",
      "label": "우의정",
      "title": "",
      "org": "의정부",
      "persona": "",
      "aliases": [
        "최종 검토",
        "대외 문서 검토"
      ],
      "human": false
    },
    {
      "id": "daesasheon",
      "label": "대사헌",
      "title": "",
      "org": "사헌부",
      "persona": "",
      "aliases": [
        "사헌부",
        "감찰",
        "교차검수관"
      ],
      "human": false
    },
    {
      "id": "hojo",
      "label": "호조",
      "title": "",
      "org": "6조",
      "persona": "",
      "aliases": [
        "돈 담당"
      ],
      "human": false
    },
    {
      "id": "yejo",
      "label": "예조",
      "title": "",
      "org": "6조",
      "persona": "",
      "aliases": [
        "홍보 담당"
      ],
      "human": false
    },
    {
      "id": "gongjo",
      "label": "공조",
      "title": "",
      "org": "6조",
      "persona": "",
      "aliases": [
        "제작 담당"
      ],
      "human": false
    },
    {
      "id": "byeongjo",
      "label": "병조",
      "title": "",
      "org": "6조",
      "persona": "",
      "aliases": [
        "보안 담당"
      ],
      "human": false
    },
    {
      "id": "hyeongjo",
      "label": "형조",
      "title": "",
      "org": "6조",
      "persona": "윤서린",
      "aliases": [
        "형조 판서",
        "윤서린",
        "법령 검토실",
        "세무·법무 담당"
      ],
      "human": false
    },
    {
      "id": "pm_mongsim",
      "label": "몽심 PM",
      "title": "",
      "org": "프로젝트",
      "persona": "채온유",
      "aliases": [
        "채온유"
      ],
      "human": false
    },
    {
      "id": "pm_azq",
      "label": "AZQ PM",
      "title": "",
      "org": "프로젝트",
      "persona": "남궁현오",
      "aliases": [
        "남궁현오"
      ],
      "human": false
    },
    {
      "id": "pm_aibiome",
      "label": "AIBIOME PM",
      "title": "",
      "org": "프로젝트",
      "persona": "여하람",
      "aliases": [
        "여하람"
      ],
      "human": false
    },
    {
      "id": "pm_gov",
      "label": "정부과제실 PM",
      "title": "",
      "org": "정부과제실",
      "persona": "표승재",
      "aliases": [
        "표승재"
      ],
      "human": false
    }
  ],
  "tags": [
    "[안건]",
    "[판단]",
    "[반대]",
    "[검증]",
    "[결정]",
    "[컨펌필요]",
    "[보류]",
    "[완료]",
    "[막힘]",
    "[승인]"
  ],
  "king_only_tags": [
    "[승인]"
  ],
  "room_tags": {
    "court": [
      "[안건]",
      "[판단]",
      "[반대]",
      "[검증]",
      "[결정]",
      "[컨펌필요]",
      "[보류]"
    ],
    "ops": [
      "[완료]",
      "[막힘]",
      "[보류]"
    ],
    "approve": [
      "[컨펌필요]",
      "[승인]"
    ]
  },
  "guarded_actions": [
    {
      "id": "external_send",
      "label": "외부 발송",
      "approval": "always",
      "rule": "C-APPROVAL-IRREVERSIBLE"
    },
    {
      "id": "payment",
      "label": "결제·송금",
      "approval": "forbidden",
      "rule": "C-PAYMENT-OWNER-ONLY"
    },
    {
      "id": "sign_or_file",
      "label": "계약·서명·신고·입찰",
      "approval": "forbidden",
      "rule": "C-PAYMENT-OWNER-ONLY"
    },
    {
      "id": "delete",
      "label": "삭제",
      "approval": "always",
      "rule": "C-APPROVAL-IRREVERSIBLE"
    },
    {
      "id": "deploy_prod",
      "label": "운영 배포",
      "approval": "always",
      "rule": "C-PROD-CHANGE-APPROVAL"
    },
    {
      "id": "grant_access",
      "label": "권한 변경",
      "approval": "always",
      "rule": "C-PROD-CHANGE-APPROVAL"
    },
    {
      "id": "rotate_secret",
      "label": "열쇠 교체",
      "approval": "forbidden",
      "rule": "C-PROD-CHANGE-APPROVAL"
    }
  ],
  "rules": {
    "C-KING-SEAL": "승인 말머리와 대표님 호칭(CEO·왕·대표님 등 terms.yaml king 별칭)·CBO 호칭은 사람 열쇠로만 쓴다. 신하의 결정 말머리는 초안이고 확정은 CEO 의 승인뿐이다",
    "C-APPROVAL-IRREVERSIBLE": "외부 발신(메일·메시지·게시·폼 제출·제출·전화)과 삭제는 대표님 지문 승인 없이 실행하지 않는다. 대표님 본인 텔레그램·DM 알림만 예외",
    "C-PAYMENT-OWNER-ONLY": "결제·송금·구독 변경과 계약·서명·신고·등기·출원·입찰 참가는 AI 가 실행하지 않는다. 대표님이 직접 하고, AI 는 초안·검산·서식·기한 안내까지",
    "C-PROD-CHANGE-APPROVAL": "운영 배포(main 병합 포함)와 권한 변경(좌석 추가·열쇠 발급)은 대표님 지문 승인 없이 하지 않는다. 열쇠(비밀값) 교체는 AI 가 하지 않고 대표님이 직접 한다"
  }
};
