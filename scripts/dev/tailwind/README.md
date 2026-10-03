# Tailwind 离线构建

`web/templates/index.html` 之前用 CDN JIT (`cdn.tailwindcss.com`) 实时编译，已改为静态预编译产物 `web/static/lib/tailwind.css`。

## 重新生成

页面新增/修改了 Tailwind 类名后，运行（需要 node/npm）：

```bash
cd "scripts/dev/tailwind"
npm install
npm run build
```

`tailwind.config.js` 的 `content` 指向 `web/templates/index.html`，`plugins` 含 `@tailwindcss/container-queries`（对应原 CDN URL 的 `?plugins=container-queries`）。`input.css` 保留 `@tailwind base` 以维持 CDN 版默认开启的 preflight 重置。

`node_modules/` 和 `package-lock.json` 不提交到仓库（gitignore 已覆盖 node_modules；如未覆盖需自行忽略）。
