// 어전회의 AI 사무실 — 서비스 워커 (폰 홈 화면 설치용)
// 보안상 아무것도 저장(캐시)하지 않는다. 메시지·첨부·열쇠가 기기 캐시에 남지 않게 하기 위함.
// 오프라인일 때만 짧은 안내를 보여준다.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', (e) => {
  if (e.request.mode !== 'navigate') return; // API·첨부 요청은 손대지 않는다
  e.respondWith(
    fetch(e.request).catch(
      () =>
        new Response(
          '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">' +
            '<body style="background:#0d0f13;color:#e8ecf3;font-family:sans-serif;padding:24px">' +
            '<h2>🏯 연결이 끊겼습니다</h2><p>인터넷 연결을 확인한 뒤 다시 열어주세요.</p></body>',
          { headers: { 'content-type': 'text/html; charset=utf-8' } }
        )
    )
  );
});
