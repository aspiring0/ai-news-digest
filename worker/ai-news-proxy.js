// ai-news 反向代理 Worker
// 部署后访问 https://<你的worker名>.<你的子域>.workers.dev/ 即可打开站点
// 注意：Cloudflare Worker 不允许回源到裸 IP，故用 nip.io 域名（解析回同一 IP）
const ORIGIN = "http://198.23.159.20.nip.io";

export default {
  async fetch(request) {
    const url = new URL(request.url);
    const upstream = new URL(ORIGIN);
    url.protocol = upstream.protocol;
    url.hostname = upstream.hostname;
    url.port = upstream.port;

    const req = new Request(url, request);
    req.headers.set("Host", upstream.hostname);
    // 让源站看到真实访客 IP（app 若记录日志可用）
    req.headers.set("X-Forwarded-Host", new URL(request.url).hostname);
    // 静态资源让 Cloudflare 边缘缓存，动态页面直通
    let cacheKey = null;
    if (request.method === "GET" && /^\/(static)\//.test(url.pathname)) {
      cacheKey = new Request(url, { method: "GET" });
    }
    return fetch(req, cacheKey ? { cf: { cacheKey } } : {});
  },
};
