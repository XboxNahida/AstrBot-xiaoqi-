/* 本地页面适配：所有API经Qt消息桥，不创建HTTP服务或旧后台SSE。 */
(() => {
  const waiting = new Map();
  let sequence = 0, careBase = {}, pendingPrefs = 0;
  window.__xiaoqiQueue = [];
  window.__xiaoqiSend = message => window.__xiaoqiBridge
    ? window.__xiaoqiBridge.send(JSON.stringify(message)) : window.__xiaoqiQueue.push(message);
  window.chrome = window.chrome || {};
  window.chrome.webview = {postMessage: window.__xiaoqiSend};
  function request(path, options = {}) {
    return new Promise((resolve, reject) => {
      const id = ++sequence;
      const isPrefs = path === '/api/pet-prefs' && options.method === 'POST';
      const base = structuredClone(careBase);
      if (isPrefs) {
        pendingPrefs++;
        const patch = JSON.parse(options.body || '{}');
        if (patch.care) careBase = structuredClone(patch.care);
      }
      const timer = setTimeout(() => {
        waiting.delete(id); if (isPrefs) pendingPrefs--;
        reject(new Error('本地面板响应超时'));
      }, 5000);
      waiting.set(id, {resolve, reject, timer, isPrefs});
      window.__xiaoqiSend({type: 'localApi', id, path, method: options.method || 'GET',
        body: options.body || null, careBase: base});
    });
  }
  window.__xiaoqiReply = (id, body) => {
    const pending = waiting.get(id);
    if (!pending) return;
    waiting.delete(id); clearTimeout(pending.timer);
    if (pending.isPrefs) pendingPrefs--;
    if (!pendingPrefs && body.prefs) window.__xiaoqiEmit('prefs', body.prefs);
    pending.resolve(new Response(JSON.stringify(body), {status: body.ok === false ? 400 : 200,
      headers: {'Content-Type': 'application/json'}}));
  };
  window.fetch = (url, options) => {
    const parsed = new URL(String(url), location.href);
    if (parsed.origin !== location.origin || /^(https?|wss?):$/.test(parsed.protocol))
      return Promise.reject(new Error('本地互动面板禁止网络请求'));
    const marker = parsed.pathname.match(/\/(api\/.*|health|sheets\/manifest\.json)$/);
    if (!marker) return Promise.reject(new Error('本地资源路径不受支持'));
    return request('/' + marker[1], options);
  };
  const events = new Set();
  window.EventSource = class extends EventTarget {
    constructor() { super(); this.readyState = 1; events.add(this); }
    close() { this.readyState = 2; events.delete(this); }
  };
  window.__xiaoqiEmit = (name, data) => {
    // 有本地修改等待确认时，不让较早的服务快照回滚网页或下一条增量基线。
    if (name === 'prefs' && pendingPrefs) return;
    if (name === 'prefs' && data.care) careBase = structuredClone(data.care);
    for (const event of events) event.dispatchEvent(new MessageEvent(name, {data: JSON.stringify(data)}));
  };
  new QWebChannel(qt.webChannelTransport, channel => {
    window.__xiaoqiBridge = channel.objects.xiaoqi;
    window.__xiaoqiQueue.splice(0).forEach(window.__xiaoqiSend);
  });
  addEventListener('pagehide', () => {
    for (const pending of waiting.values()) { clearTimeout(pending.timer); pending.reject(new Error('页面已关闭')); }
    waiting.clear(); events.clear();
  });
})();
