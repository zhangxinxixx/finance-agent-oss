import { defineConfig, loadEnv, type ProxyOptions } from 'vite'
import react from '@vitejs/plugin-react'

const proxyTarget = process.env.VITE_PROXY_TARGET || "http://127.0.0.1:8000";

const auditHeader = "x-finance-audit-token";
const auditReadPath = /^\/api\/(?:scheduler\/day-calls|gold\/workspace\/(?:drafts|revisions)\/[^/]+|llm\/audits(?:\/[^/]+)?)\/?$/;
const loopbackPeer = /^(?:127\.\d+\.\d+\.\d+|::1|::ffff:127\.\d+\.\d+\.\d+)$/;
const loopbackHost = /^(?:localhost|127\.\d+\.\d+\.\d+|\[::1\])(?::\d+)?$/;

const configureAuditProxy: ProxyOptions["configure"] = (proxy) => {
  const token = process.env.FINANCE_AGENT_AUDIT_READER_TOKEN?.trim();
  if (!token) return;

  proxy.on("proxyReq", (proxyReq, req) => {
    const pathname = req.url?.split("?", 1)[0] ?? "";
    if (req.method !== "GET" || !auditReadPath.test(pathname) || auditHeader in req.headers) return;

    // The proxy's service credential is for direct local access.
    const { host, origin, "sec-fetch-site": fetchSite } = req.headers;
    if (!loopbackPeer.test(req.socket.remoteAddress ?? "") || !loopbackHost.test(host ?? "")) return;
    // http-proxy populates X-Forwarded-* before emitting proxyReq. Check inbound headers.
    if (req.rawHeaders.some((header, i) => i % 2 === 0 && /^(?:forwarded|x-forwarded-(?:for|host))$/i.test(header))) return;
    if (fetchSite && fetchSite !== "same-origin" && fetchSite !== "none") return;
    if (origin && origin !== `http://${host}` && origin !== `https://${host}`) return;

    proxyReq.setHeader(auditHeader, token);
  });
};

export default defineConfig(({ mode }) => ({
  plugins: [react()],
  resolve: {
    alias: {
      '@': '/src',
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/dagster/graphql": {
        target: process.env.VITE_DAGSTER_TARGET || "http://127.0.0.1:3333",
        changeOrigin: true,
        rewrite: () => "/graphql",
      },
      "/api/gold/workspace": {
        target: loadEnv(mode, __dirname, "GOLD_WORKSPACE_").GOLD_WORKSPACE_API_TARGET || proxyTarget,
        changeOrigin: true,
        xfwd: true,
        configure: configureAuditProxy,
      },
      "/api/market/gold-orderflow-study": {
        target: loadEnv(mode, __dirname, "GOLD_STUDY_").GOLD_STUDY_API_TARGET || proxyTarget,
        changeOrigin: true,
        xfwd: true,
      },
      "/api": {
        target: proxyTarget,
        changeOrigin: true,
        xfwd: true,
        configure: configureAuditProxy,
      },
    },
  },
  test: {
    globals: true,
    environment: 'jsdom',
    setupFiles: './src/test/setup.ts',
    include: ['src/**/*.test.ts', 'src/**/*.test.tsx'],
    // The two standalone Node checks run in test:reports-request-dedupe and test:markdown-viewer.
    exclude: [
      'node_modules', 'dist', '.idea', '.git', 'src/test/**',
      'src/adapters/inFlightRequest.test.ts', 'src/components/reports/markdownViewerModel.test.ts',
    ],
    mockReset: true,
    coverage: {
      provider: 'v8',
      reporter: ['text', 'json', 'html'],
      exclude: [
        'node_modules',
        'src/test/',
        '**/*.d.ts',
        '**/*.config.*',
        'src/adapters/*.test.ts',
      ],
    },
  },
}))
