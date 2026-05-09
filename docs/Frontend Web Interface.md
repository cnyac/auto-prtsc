<!-- 数据管理 - 形态复盘引擎 -->
<!DOCTYPE html>

<html class="light" lang="en"><head>
<meta charset="utf-8"/>
<meta content="width=device-width, initial-scale=1.0" name="viewport"/>
<title>形态复盘引擎 - 数据管理</title>
<script src="https://cdn.tailwindcss.com?plugins=forms,container-queries"></script>
<link href="https://fonts.googleapis.com/css2?family=Material+Symbols+Outlined:wght,FILL@100..700,0..1&amp;display=swap" rel="stylesheet"/>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&amp;family=JetBrains+Mono:wght@400;500&amp;family=Newsreader:wght@400;600&amp;display=swap" rel="stylesheet"/>
<link href="https://fonts.googleapis.com/css2?family=Material+Symbols+Outlined:wght,FILL@100..700,0..1&amp;display=swap" rel="stylesheet"/>
<style>
        .material-symbols-outlined {
            font-family: 'Material Symbols Outlined';
            font-weight: normal;
            font-style: normal;
            font-size: 24px;
            line-height: 1;
            letter-spacing: normal;
            text-transform: none;
            display: inline-block;
            white-space: nowrap;
            word-wrap: normal;
            direction: ltr;
            -webkit-font-feature-settings: 'liga';
            -webkit-font-smoothing: antialiased;
        }
    </style>
<script id="tailwind-config">
        tailwind.config = {
            darkMode: "class",
            theme: {
                extend: {
                    "colors": {
                        "on-primary": "#ffffff",
                        "inverse-primary": "#ffb59d",
                        "inverse-on-surface": "#f3f0ee",
                        "tertiary-fixed": "#e8e2d7",
                        "on-background": "#1c1c1a",
                        "on-tertiary": "#ffffff",
                        "surface": "#fcf9f6",
                        "secondary-container": "#e6e2de",
                        "primary": "#8f482f",
                        "surface-tint": "#924a31",
                        "error": "#ba1a1a",
                        "secondary-fixed": "#e6e2de",
                        "on-tertiary-fixed-variant": "#49473f",
                        "tertiary-fixed-dim": "#cbc6bb",
                        "on-surface": "#1c1c1a",
                        "surface-container-highest": "#e5e2e0",
                        "surface-container-lowest": "#ffffff",
                        "surface-variant": "#e5e2e0",
                        "on-tertiary-fixed": "#1d1b15",
                        "tertiary": "#5f5c53",
                        "on-secondary": "#ffffff",
                        "on-error": "#ffffff",
                        "primary-fixed": "#ffdbd0",
                        "surface-dim": "#dcd9d7",
                        "surface-container-low": "#f6f3f1",
                        "on-primary-fixed-variant": "#75331c",
                        "secondary-fixed-dim": "#cac6c2",
                        "on-primary-container": "#fffbff",
                        "surface-container-high": "#ebe8e5",
                        "primary-fixed-dim": "#ffb59d",
                        "on-error-container": "#93000a",
                        "on-secondary-fixed-variant": "#484644",
                        "outline": "#87736d",
                        "surface-container": "#f0edeb",
                        "inverse-surface": "#31302f",
                        "background": "#fcf9f6",
                        "on-primary-fixed": "#390c00",
                        "on-secondary-container": "#666461",
                        "surface-bright": "#fcf9f6",
                        "outline-variant": "#dac1ba",
                        "on-tertiary-container": "#fffbff",
                        "on-secondary-fixed": "#1c1b19",
                        "error-container": "#ffdad6",
                        "secondary": "#605e5b",
                        "on-surface-variant": "#54433e",
                        "tertiary-container": "#78746b",
                        "primary-container": "#ad5f45"
                    },
                    "borderRadius": {
                        "DEFAULT": "0.25rem",
                        "lg": "0.5rem",
                        "xl": "0.75rem",
                        "full": "9999px"
                    },
                    "spacing": {
                        "stack-sm": "8px",
                        "gutter": "24px",
                        "stack-md": "16px",
                        "inset-squish": "12px 20px",
                        "stack-lg": "32px",
                        "section": "96px"
                    },
                    "fontFamily": {
                        "body-md": ["Inter"],
                        "code": ["JetBrains Mono"],
                        "display-lg": ["Newsreader"],
                        "headline-md": ["Newsreader"],
                        "body-lg": ["Inter"],
                        "ui-label": ["Inter"],
                        "display-xl": ["Newsreader"]
                    },
                    "fontSize": {
                        "body-md": ["16px", { "lineHeight": "1.5", "fontWeight": "400" }],
                        "code": ["14px", { "lineHeight": "1.6", "fontWeight": "400" }],
                        "display-lg": ["48px", { "lineHeight": "1.15", "letterSpacing": "-0.02em", "fontWeight": "400" }],
                        "headline-md": ["32px", { "lineHeight": "1.2", "letterSpacing": "-0.01em", "fontWeight": "400" }],
                        "body-lg": ["18px", { "lineHeight": "1.6", "fontWeight": "400" }],
                        "ui-label": ["14px", { "lineHeight": "1", "letterSpacing": "0.02em", "fontWeight": "500" }],
                        "display-xl": ["64px", { "lineHeight": "1.1", "letterSpacing": "-0.03em", "fontWeight": "400" }]
                    }
                }
            }
        }
    </script>
</head>
<body class="bg-surface text-on-surface font-body-md antialiased min-h-screen flex flex-col">
<!-- TopNavBar -->
<header class="bg-surface dark:bg-inverse-surface border-b border-outline-variant dark:border-outline fixed top-0 w-full z-50 flex justify-between items-center px-gutter h-16 max-w-7xl mx-auto flat no shadows">
<div class="flex items-center gap-gutter">
<span class="font-headline-md text-headline-md font-bold text-primary dark:text-inverse-primary">形态复盘引擎</span>
<nav class="hidden md:flex gap-stack-md ml-stack-lg">
<a class="font-body-md text-body-md text-on-surface-variant dark:text-surface-variant hover:text-primary dark:hover:text-inverse-primary transition-colors py-4" href="#">控制中心</a>
<a class="font-body-md text-body-md text-on-surface-variant dark:text-surface-variant hover:text-primary dark:hover:text-inverse-primary transition-colors py-4" href="#">形态匹配</a>
<a class="font-body-md text-body-md text-primary dark:text-inverse-primary border-b-2 border-primary dark:border-inverse-primary pb-1 Active: opacity-80 transition-all duration-200 py-4" href="#">数据管理</a>
<a class="font-body-md text-body-md text-on-surface-variant dark:text-surface-variant hover:text-primary dark:hover:text-inverse-primary transition-colors py-4" href="#">报告库</a>
</nav>
</div>
<div class="flex items-center gap-stack-sm">
<button class="text-on-surface-variant hover:text-primary transition-colors p-2">
<span class="material-symbols-outlined" data-icon="settings">settings</span>
</button>
<button class="text-on-surface-variant hover:text-primary transition-colors p-2">
<span class="material-symbols-outlined" data-icon="account_circle">account_circle</span>
</button>
</div>
</header>
<div class="flex flex-1 pt-16">
<!-- SideNavBar -->
<aside class="bg-surface-container dark:bg-inverse-surface hidden lg:flex flex-col fixed left-0 top-16 h-[calc(100vh-104px)] p-stack-md w-64 bg-surface-container-low dark:bg-surface-dim flat no shadows border-r border-outline-variant">
<div class="mb-stack-lg px-stack-sm mt-stack-md">
<h2 class="font-headline-md text-headline-md text-on-surface text-xl">市场切换</h2>
<p class="font-ui-label text-ui-label text-on-surface-variant mt-2">选择分析环境</p>
</div>
<nav class="flex flex-col gap-stack-sm">
<a class="flex items-center gap-stack-sm p-stack-sm bg-primary-container text-on-primary-container rounded-lg font-bold Active: scale-95 transition-transform" href="#">
<span class="material-symbols-outlined" data-icon="trending_up">trending_up</span>
<span class="font-ui-label text-ui-label">A股引擎</span>
</a>
<a class="flex items-center gap-stack-sm p-stack-sm text-on-surface-variant hover:bg-secondary-container rounded-lg hover:bg-secondary-container dark:hover:bg-secondary" href="#">
<span class="material-symbols-outlined" data-icon="public">public</span>
<span class="font-ui-label text-ui-label">美股引擎</span>
</a>
</nav>
</aside>
<!-- Main Canvas -->
<main class="flex-1 lg:ml-64 w-full max-w-5xl mx-auto px-gutter py-section space-y-section pb-32">
<!-- Page Header & Action Row -->
<header class="space-y-stack-md">
<h1 class="font-display-lg text-display-lg text-on-surface">Data Management</h1>
<p class="font-body-lg text-body-lg text-on-surface-variant max-w-2xl">Synchronize and audit market data repositories. Configure temporal ranges for deep-scan analysis.</p>
<div class="flex flex-wrap items-end gap-stack-md pt-stack-md border-t border-outline-variant">
<div class="flex flex-col gap-2">
<label class="font-ui-label text-ui-label text-on-surface-variant">Extend Data Until</label>
<input class="bg-transparent border-b border-outline focus:border-primary focus:ring-0 font-body-md text-body-md px-0 py-2 w-48 text-on-surface" type="date"/>
</div>
<div class="flex gap-stack-sm">
<button class="bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container rounded-lg font-ui-label text-ui-label px-6 py-2.5 transition-colors shadow-sm">
                            Update A股
                        </button>
<button class="bg-transparent border border-outline text-on-surface hover:bg-surface-container rounded-lg font-ui-label text-ui-label px-6 py-2.5 transition-colors">
                            Update 美股
                        </button>
</div>
</div>
</header>
<!-- Section A: Data Overview (Bento Grid) -->
<section class="grid grid-cols-1 md:grid-cols-2 gap-stack-lg">
<!-- A Share Card -->
<article class="bg-surface-container rounded-xl p-stack-lg border border-outline-variant">
<div class="flex justify-between items-start mb-stack-md">
<h3 class="font-headline-md text-headline-md text-on-surface text-2xl">A股 Repository</h3>
<span class="px-2 py-1 bg-primary-container text-on-primary-container font-ui-label text-ui-label rounded">Active</span>
</div>
<div class="space-y-stack-md">
<div class="flex justify-between border-b border-outline-variant pb-2">
<span class="font-body-md text-body-md text-on-surface-variant">Indexed Securities</span>
<span class="font-code text-code text-on-surface">5,342</span>
</div>
<div class="flex justify-between border-b border-outline-variant pb-2">
<span class="font-body-md text-body-md text-on-surface-variant">Data Horizon</span>
<span class="font-code text-code text-on-surface">2010.01.01 - 2024.05.20</span>
</div>
<div class="flex justify-between pb-2">
<span class="font-body-md text-body-md text-on-surface-variant">Storage Volume</span>
<span class="font-code text-code text-on-surface">42.8 GB</span>
</div>
</div>
</article>
<!-- US Share Card -->
<article class="bg-surface-container-low rounded-xl p-stack-lg border border-outline-variant opacity-80">
<div class="flex justify-between items-start mb-stack-md">
<h3 class="font-headline-md text-headline-md text-on-surface text-2xl">美股 Repository</h3>
<span class="px-2 py-1 bg-surface-dim text-on-surface-variant font-ui-label text-ui-label rounded">Idle</span>
</div>
<div class="space-y-stack-md">
<div class="flex justify-between border-b border-outline-variant pb-2">
<span class="font-body-md text-body-md text-on-surface-variant">Indexed Securities</span>
<span class="font-code text-code text-on-surface">12,108</span>
</div>
<div class="flex justify-between border-b border-outline-variant pb-2">
<span class="font-body-md text-body-md text-on-surface-variant">Data Horizon</span>
<span class="font-code text-code text-on-surface">2005.01.01 - 2024.05.18</span>
</div>
<div class="flex justify-between pb-2">
<span class="font-body-md text-body-md text-on-surface-variant">Storage Volume</span>
<span class="font-code text-code text-on-surface">156.2 GB</span>
</div>
</div>
</article>
</section>
<!-- Section B: Live Crawler Progress -->
<section class="bg-inverse-surface rounded-xl p-stack-lg shadow-sm border border-outline">
<div class="flex justify-between items-end mb-stack-md">
<div>
<h3 class="font-ui-label text-ui-label text-inverse-primary tracking-widest uppercase mb-1">Live Operation</h3>
<h2 class="font-headline-md text-headline-md text-inverse-on-surface text-2xl">A股 Crawler Progress</h2>
</div>
<div class="text-right">
<span class="font-display-lg text-display-lg text-inverse-on-surface block leading-none">68%</span>
</div>
</div>
<div class="w-full bg-surface-dim rounded-full h-2 mb-stack-md overflow-hidden">
<div class="bg-primary h-2 rounded-full" style="width: 68%"></div>
</div>
<div class="flex justify-between items-center font-code text-code">
<span class="text-secondary-fixed-dim">Processed: 3,632 / 5,342</span>
<div class="flex gap-stack-md">
<span class="text-primary flex items-center gap-1">
<span class="material-symbols-outlined text-[16px]" data-icon="warning">warning</span>
                            12 Warnings
                        </span>
<span class="text-error flex items-center gap-1">
<span class="material-symbols-outlined text-[16px]" data-icon="error">error</span>
                            2 Errors
                        </span>
</div>
</div>
</section>
<!-- Section C: Log Viewer -->
<section class="bg-[#181715] rounded-xl overflow-hidden border border-[#31302f]">
<div class="bg-[#262524] px-stack-md py-3 flex items-center border-b border-[#31302f]">
<div class="flex gap-2">
<div class="w-3 h-3 rounded-full bg-[#49473f]"></div>
<div class="w-3 h-3 rounded-full bg-[#49473f]"></div>
<div class="w-3 h-3 rounded-full bg-[#49473f]"></div>
</div>
<span class="ml-stack-md font-ui-label text-ui-label text-[#cbc6bb]">terminal-session.log</span>
</div>
<div class="p-stack-md font-code text-code text-[#cbc6bb] h-64 overflow-y-auto space-y-1">
<div class="flex"><span class="text-[#605e5b] w-24 shrink-0">14:02:11</span><span>[INFO] Initializing worker pool (threads=8)...</span></div>
<div class="flex"><span class="text-[#605e5b] w-24 shrink-0">14:02:12</span><span>[INFO] Connecting to primary upstream node.</span></div>
<div class="flex"><span class="text-[#605e5b] w-24 shrink-0">14:02:15</span><span>[INFO] Establishing session token... OK.</span></div>
<div class="flex"><span class="text-[#605e5b] w-24 shrink-0">14:02:22</span><span>[INFO] Batch processing SH600000 -&gt; SH600100</span></div>
<div class="flex"><span class="text-[#605e5b] w-24 shrink-0">14:02:28</span><span class="text-primary">[WARN] Rate limit threshold approaching for node_03. Throttling requests.</span></div>
<div class="flex"><span class="text-[#605e5b] w-24 shrink-0">14:02:35</span><span>[INFO] Batch processing SH600101 -&gt; SH600200</span></div>
<div class="flex"><span class="text-[#605e5b] w-24 shrink-0">14:02:41</span><span class="text-error">[ERR] Timeout received from SH600188. Marking for retry.</span></div>
<div class="flex"><span class="text-[#605e5b] w-24 shrink-0">14:02:45</span><span>[INFO] Retry SH600188 successful. Appending to local store.</span></div>
<div class="flex"><span class="text-[#605e5b] w-24 shrink-0">14:02:50</span><span>[INFO] Awaiting next chunk...</span></div>
</div>
</section>
</main>
</div>
<!-- BottomNavBar (Mobile) -->
<nav class="bg-inverse-surface dark:bg-surface-container-lowest fixed bottom-0 w-full z-50 flex items-center px-4 space-x-6 md:hidden h-10 shadow-sm bg-inverse-surface dark:bg-surface-container-highest overflow-x-auto">
<a class="text-surface-variant flex items-center gap-2 font-code text-code hover:text-on-primary-fixed transition-opacity duration-150 whitespace-nowrap" href="#">
<span class="material-symbols-outlined text-[18px]" data-icon="check_circle">check_circle</span>
            就绪
        </a>
<a class="text-surface-variant flex items-center gap-2 font-code text-code hover:text-on-primary-fixed transition-opacity duration-150 whitespace-nowrap" href="#">
<span class="material-symbols-outlined text-[18px]" data-icon="play_arrow">play_arrow</span>
            A股: 运行中
        </a>
<a class="text-surface-variant flex items-center gap-2 font-code text-code hover:text-on-primary-fixed transition-opacity duration-150 whitespace-nowrap" href="#">
<span class="material-symbols-outlined text-[18px]" data-icon="stop">stop</span>
            美股: 停止
        </a>
<a class="text-primary-fixed-dim flex items-center gap-2 font-code text-code hover:text-on-primary-fixed transition-opacity duration-150 whitespace-nowrap" href="#">
<span class="material-symbols-outlined text-[18px]" data-icon="terminal">terminal</span>
            日志
        </a>
</nav>
<!-- Footer -->
<footer class="bg-inverse-surface dark:bg-surface-dim full-width p-section border-t border-outline flat no shadows w-full py-12 px-gutter flex flex-col items-center gap-4 mt-auto md:ml-64 w-[calc(100%-16rem)] md:w-auto">
<div class="flex gap-stack-lg mb-stack-sm">
<a class="font-ui-label text-ui-label text-surface-variant hover:text-on-primary-fixed-variant opacity-90 hover:opacity-100 transition-opacity" href="#">技术文档</a>
<a class="font-ui-label text-ui-label text-surface-variant hover:text-on-primary-fixed-variant opacity-90 hover:opacity-100 transition-opacity" href="#">API接口</a>
<a class="font-ui-label text-ui-label text-surface-variant hover:text-on-primary-fixed-variant opacity-90 hover:opacity-100 transition-opacity" href="#">免责声明</a>
<a class="font-ui-label text-ui-label text-surface-variant hover:text-on-primary-fixed-variant opacity-90 hover:opacity-100 transition-opacity" href="#">联系我们</a>
</div>
<p class="font-ui-label text-ui-label text-surface-variant">© 2024 形态复盘引擎 | 数字化金融研报系统</p>
</footer>
</body></html>

<!-- 形态匹配 - 形态复盘引擎 -->
<!DOCTYPE html>

<html lang="zh-CN"><head>
<meta charset="utf-8"/>
<meta content="width=device-width, initial-scale=1.0" name="viewport"/>
<title>形态匹配运算</title>
<script src="https://cdn.tailwindcss.com?plugins=forms,container-queries"></script>
<link href="https://fonts.googleapis.com/css2?family=Material+Symbols+Outlined:wght,FILL@100..700,0..1&amp;display=swap" rel="stylesheet"/>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&amp;family=Newsreader:wght@400;500;600;700&amp;family=JetBrains+Mono:wght@400;500&amp;display=swap" rel="stylesheet"/>
<link href="https://fonts.googleapis.com/css2?family=Material+Symbols+Outlined:wght,FILL@100..700,0..1&amp;display=swap" rel="stylesheet"/>
<script id="tailwind-config">
        tailwind.config = {
            darkMode: "class",
            theme: {
                extend: {
                    "colors": {
                        "on-primary": "#ffffff",
                        "inverse-primary": "#ffb59d",
                        "inverse-on-surface": "#f3f0ee",
                        "tertiary-fixed": "#e8e2d7",
                        "on-background": "#1c1c1a",
                        "on-tertiary": "#ffffff",
                        "surface": "#fcf9f6",
                        "secondary-container": "#e6e2de",
                        "primary": "#8f482f",
                        "surface-tint": "#924a31",
                        "error": "#ba1a1a",
                        "secondary-fixed": "#e6e2de",
                        "on-tertiary-fixed-variant": "#49473f",
                        "tertiary-fixed-dim": "#cbc6bb",
                        "on-surface": "#1c1c1a",
                        "surface-container-highest": "#e5e2e0",
                        "surface-container-lowest": "#ffffff",
                        "surface-variant": "#e5e2e0",
                        "on-tertiary-fixed": "#1d1b15",
                        "tertiary": "#5f5c53",
                        "on-secondary": "#ffffff",
                        "on-error": "#ffffff",
                        "primary-fixed": "#ffdbd0",
                        "surface-dim": "#dcd9d7",
                        "surface-container-low": "#f6f3f1",
                        "on-primary-fixed-variant": "#75331c",
                        "secondary-fixed-dim": "#cac6c2",
                        "on-primary-container": "#fffbff",
                        "surface-container-high": "#ebe8e5",
                        "primary-fixed-dim": "#ffb59d",
                        "on-error-container": "#93000a",
                        "on-secondary-fixed-variant": "#484644",
                        "outline": "#87736d",
                        "surface-container": "#f0edeb",
                        "inverse-surface": "#31302f",
                        "background": "#fcf9f6",
                        "on-primary-fixed": "#390c00",
                        "on-secondary-container": "#666461",
                        "surface-bright": "#fcf9f6",
                        "outline-variant": "#dac1ba",
                        "on-tertiary-container": "#fffbff",
                        "on-secondary-fixed": "#1c1b19",
                        "error-container": "#ffdad6",
                        "secondary": "#605e5b",
                        "on-surface-variant": "#54433e",
                        "tertiary-container": "#78746b",
                        "primary-container": "#ad5f45"
                    },
                    "borderRadius": {
                        "DEFAULT": "0.25rem",
                        "lg": "0.5rem",
                        "xl": "0.75rem",
                        "full": "9999px"
                    },
                    "spacing": {
                        "stack-sm": "8px",
                        "gutter": "24px",
                        "stack-md": "16px",
                        "inset-squish": "12px 20px",
                        "stack-lg": "32px",
                        "section": "96px"
                    },
                    "fontFamily": {
                        "body-md": ["Inter"],
                        "code": ["JetBrains Mono"],
                        "display-lg": ["Newsreader"],
                        "headline-md": ["Newsreader"],
                        "body-lg": ["Inter"],
                        "ui-label": ["Inter"],
                        "display-xl": ["Newsreader"]
                    },
                    "fontSize": {
                        "body-md": ["16px", { "lineHeight": "1.5", "fontWeight": "400" }],
                        "code": ["14px", { "lineHeight": "1.6", "fontWeight": "400" }],
                        "display-lg": ["48px", { "lineHeight": "1.15", "letterSpacing": "-0.02em", "fontWeight": "400" }],
                        "headline-md": ["32px", { "lineHeight": "1.2", "letterSpacing": "-0.01em", "fontWeight": "400" }],
                        "body-lg": ["18px", { "lineHeight": "1.6", "fontWeight": "400" }],
                        "ui-label": ["14px", { "lineHeight": "1", "letterSpacing": "0.02em", "fontWeight": "500" }],
                        "display-xl": ["64px", { "lineHeight": "1.1", "letterSpacing": "-0.03em", "fontWeight": "400" }]
                    }
                }
            }
        }
    </script>
<style>
        body { background-color: theme('colors.background'); color: theme('colors.on-background'); }
        .hairline { border: 1px solid theme('colors.surface-container-highest'); }
        .hairline-b { border-bottom: 1px solid theme('colors.surface-container-highest'); }
        .material-symbols-outlined { font-variation-settings: 'FILL' 0, 'wght' 400, 'GRAD' 0, 'opsz' 24; }
        .material-symbols-outlined[data-weight="fill"] { font-variation-settings: 'FILL' 1, 'wght' 400, 'GRAD' 0, 'opsz' 24; }
    </style>
</head>
<body class="font-body-md text-body-md antialiased min-h-screen flex flex-col">
<!-- TopNavBar -->
<header class="fixed top-0 w-full z-50 flex justify-between items-center px-gutter h-16 max-w-7xl mx-auto bg-surface border-b border-outline-variant flat no shadows">
<div class="font-headline-md text-headline-md font-bold text-primary">
            形态复盘引擎
        </div>
<nav class="hidden md:flex space-x-6">
<a class="text-on-surface-variant font-ui-label text-ui-label hover:text-primary transition-colors" href="#">控制中心</a>
<a class="text-primary border-b-2 border-primary pb-1 font-ui-label text-ui-label opacity-80 transition-all duration-200" href="#">形态匹配</a>
<a class="text-on-surface-variant font-ui-label text-ui-label hover:text-primary transition-colors" href="#">数据管理</a>
<a class="text-on-surface-variant font-ui-label text-ui-label hover:text-primary transition-colors" href="#">报告库</a>
</nav>
<div class="flex items-center space-x-4">
<button class="text-on-surface-variant hover:text-primary transition-colors">
<span class="material-symbols-outlined" data-icon="settings">settings</span>
</button>
<button class="text-on-surface-variant hover:text-primary transition-colors">
<span class="material-symbols-outlined" data-icon="account_circle">account_circle</span>
</button>
</div>
</header>
<!-- SideNavBar (Hidden on Mobile) -->
<aside class="hidden lg:flex flex-col fixed left-0 top-16 h-[calc(100vh-104px)] p-stack-md w-64 bg-surface-container-low flat no shadows">
<div class="mb-8">
<h2 class="font-headline-md text-headline-md text-on-surface">市场切换</h2>
<p class="font-ui-label text-ui-label text-on-surface-variant mt-2">选择分析环境</p>
</div>
<nav class="flex flex-col gap-2">
<button class="flex items-center gap-3 p-3 bg-primary-container text-on-primary-container rounded-lg font-bold font-ui-label text-ui-label hover:bg-secondary-container transition-colors scale-95 transition-transform">
<span class="material-symbols-outlined" data-icon="trending_up">trending_up</span>
                A股引擎
            </button>
<button class="flex items-center gap-3 p-3 text-on-surface-variant rounded-lg font-ui-label text-ui-label hover:bg-secondary-container transition-colors">
<span class="material-symbols-outlined" data-icon="public">public</span>
                美股引擎
            </button>
</nav>
</aside>
<!-- Main Content Canvas -->
<main class="flex-grow lg:ml-64 mt-16 pb-10 max-w-4xl mx-auto w-full px-gutter pt-section">
<!-- Header -->
<div class="mb-section">
<h1 class="font-display-lg text-display-lg text-on-surface font-semibold mb-stack-sm">形态匹配</h1>
<p class="font-body-lg text-body-lg text-on-surface-variant">Configure parameters to scan and match structural patterns across the selected market.</p>
</div>
<!-- Search Section -->
<section class="mb-section bg-surface-container rounded-xl p-8 hairline">
<label class="block font-headline-md text-headline-md text-on-surface mb-stack-md">Target Asset</label>
<div class="relative">
<div class="absolute inset-y-0 left-0 pl-4 flex items-center pointer-events-none">
<span class="material-symbols-outlined text-outline" data-icon="search">search</span>
</div>
<input class="w-full pl-12 pr-4 py-4 bg-surface border-b border-outline-variant focus:border-primary focus:ring-0 font-body-lg text-body-lg text-on-surface bg-transparent transition-colors rounded-t-lg outline-none" placeholder="Enter stock code to search..." type="text"/>
<!-- Mock Dropdown -->
<div class="absolute w-full mt-1 bg-surface border hairline rounded-b-lg shadow-sm hidden">
<ul class="py-2">
<li class="px-4 py-3 hover:bg-surface-container cursor-pointer flex justify-between items-center">
<span class="font-code text-code font-bold">000001.SZ</span>
<span class="font-body-md text-body-md text-on-surface-variant">Ping An Bank</span>
</li>
<li class="px-4 py-3 hover:bg-surface-container cursor-pointer flex justify-between items-center">
<span class="font-code text-code font-bold">600519.SH</span>
<span class="font-body-md text-body-md text-on-surface-variant">Kweichow Moutai</span>
</li>
</ul>
</div>
</div>
</section>
<!-- Parameter Section -->
<section class="mb-section">
<h2 class="font-headline-md text-headline-md text-on-surface mb-stack-lg hairline-b pb-4">Pattern Parameters</h2>
<div class="grid grid-cols-1 md:grid-cols-2 gap-12 mt-8">
<div>
<div class="flex justify-between items-end mb-4">
<label class="font-ui-label text-ui-label text-on-surface-variant">Min Length (Days)</label>
<span class="font-display-lg text-display-lg text-primary font-semibold">5</span>
</div>
<input class="w-full h-1 bg-surface-container-highest rounded-lg appearance-none cursor-pointer accent-primary" max="30" min="5" type="range" value="5"/>
</div>
<div>
<div class="flex justify-between items-end mb-4">
<label class="font-ui-label text-ui-label text-on-surface-variant">Max Length (Days)</label>
<span class="font-display-lg text-display-lg text-primary font-semibold">30</span>
</div>
<input class="w-full h-1 bg-surface-container-highest rounded-lg appearance-none cursor-pointer accent-primary" max="30" min="5" type="range" value="30"/>
</div>
</div>
<div class="mt-12 flex justify-end">
<button class="bg-primary hover:bg-primary-container text-on-primary px-8 py-4 rounded-lg font-ui-label text-ui-label flex items-center gap-2 transition-colors">
<span class="material-symbols-outlined" data-icon="play_arrow" data-weight="fill">play_arrow</span>
                    运行全市场匹配
                </button>
</div>
</section>
<!-- Results Skeleton / Card -->
<section class="mb-section">
<div class="bg-inverse-surface rounded-xl p-8 min-h-[300px] flex flex-col justify-center items-center relative overflow-hidden">
<!-- Deep Surface Portal Effect -->
<div class="absolute inset-0 opacity-10" style="background-image: repeating-linear-gradient(45deg, #1c1c1a 0, #1c1c1a 1px, transparent 0, transparent 50%); background-size: 8px 8px;"></div>
<span class="material-symbols-outlined text-outline animate-spin mb-4" data-icon="sync" style="font-size: 48px;">sync</span>
<p class="font-code text-code text-surface-variant">Awaiting Execution...</p>
</div>
</section>
</main>
<!-- BottomNavBar (Status) -->
<nav class="fixed bottom-0 w-full z-50 flex items-center px-4 space-x-6 h-10 bg-inverse-surface shadow-sm font-code text-code">
<div class="flex items-center gap-2 text-surface-variant hover:text-on-primary-fixed transition-opacity duration-150">
<span class="material-symbols-outlined text-base" data-icon="check_circle">check_circle</span>
<span class="font-ui-label text-ui-label text-inverse-on-surface">就绪</span>
</div>
<div class="flex items-center gap-2 text-primary-fixed-dim hover:text-on-primary-fixed transition-opacity duration-150">
<span class="material-symbols-outlined text-base" data-icon="play_arrow">play_arrow</span>
<span class="font-ui-label text-ui-label text-inverse-on-surface">A股: 运行中</span>
</div>
<div class="flex items-center gap-2 text-surface-variant hover:text-on-primary-fixed transition-opacity duration-150">
<span class="material-symbols-outlined text-base" data-icon="stop">stop</span>
<span class="font-ui-label text-ui-label text-inverse-on-surface">美股: 停止</span>
</div>
<div class="flex items-center gap-2 text-surface-variant hover:text-on-primary-fixed transition-opacity duration-150 ml-auto">
<span class="material-symbols-outlined text-base" data-icon="terminal">terminal</span>
<span class="font-ui-label text-ui-label text-inverse-on-surface">日志</span>
</div>
</nav>
</body></html>

<!-- 控制中心 - 形态复盘引擎 -->
<!DOCTYPE html>

<html lang="zh-CN"><head>
<meta charset="utf-8"/>
<meta content="width=device-width, initial-scale=1.0" name="viewport"/>
<title>控制中心 - 形态复盘引擎</title>
<script src="https://cdn.tailwindcss.com?plugins=forms,container-queries"></script>
<link href="https://fonts.googleapis.com/css2?family=Material+Symbols+Outlined:wght,FILL@100..700,0..1&amp;display=swap" rel="stylesheet"/>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&amp;family=Newsreader:ital,opsz,wght@0,6..72,400;0,6..72,500;0,6..72,600;1,6..72,400&amp;family=JetBrains+Mono:wght@400;500&amp;display=swap" rel="stylesheet"/>
<link href="https://fonts.googleapis.com/css2?family=Material+Symbols+Outlined:wght,FILL@100..700,0..1&amp;display=swap" rel="stylesheet"/>
<script id="tailwind-config">
        tailwind.config = {
          darkMode: "class",
          theme: {
            extend: {
              "colors": {
                      "on-primary": "#ffffff",
                      "inverse-primary": "#ffb59d",
                      "inverse-on-surface": "#f3f0ee",
                      "tertiary-fixed": "#e8e2d7",
                      "on-background": "#1c1c1a",
                      "on-tertiary": "#ffffff",
                      "surface": "#fcf9f6",
                      "secondary-container": "#e6e2de",
                      "primary": "#8f482f",
                      "surface-tint": "#924a31",
                      "error": "#ba1a1a",
                      "secondary-fixed": "#e6e2de",
                      "on-tertiary-fixed-variant": "#49473f",
                      "tertiary-fixed-dim": "#cbc6bb",
                      "on-surface": "#1c1c1a",
                      "surface-container-highest": "#e5e2e0",
                      "surface-container-lowest": "#ffffff",
                      "surface-variant": "#e5e2e0",
                      "on-tertiary-fixed": "#1d1b15",
                      "tertiary": "#5f5c53",
                      "on-secondary": "#ffffff",
                      "on-error": "#ffffff",
                      "primary-fixed": "#ffdbd0",
                      "surface-dim": "#dcd9d7",
                      "surface-container-low": "#f6f3f1",
                      "on-primary-fixed-variant": "#75331c",
                      "secondary-fixed-dim": "#cac6c2",
                      "on-primary-container": "#fffbff",
                      "surface-container-high": "#ebe8e5",
                      "primary-fixed-dim": "#ffb59d",
                      "on-error-container": "#93000a",
                      "on-secondary-fixed-variant": "#484644",
                      "outline": "#87736d",
                      "surface-container": "#f0edeb",
                      "inverse-surface": "#31302f",
                      "background": "#fcf9f6",
                      "on-primary-fixed": "#390c00",
                      "on-secondary-container": "#666461",
                      "surface-bright": "#fcf9f6",
                      "outline-variant": "#dac1ba",
                      "on-tertiary-container": "#fffbff",
                      "on-secondary-fixed": "#1c1b19",
                      "error-container": "#ffdad6",
                      "secondary": "#605e5b",
                      "on-surface-variant": "#54433e",
                      "tertiary-container": "#78746b",
                      "primary-container": "#ad5f45"
              },
              "borderRadius": {
                      "DEFAULT": "0.25rem",
                      "lg": "0.5rem",
                      "xl": "0.75rem",
                      "full": "9999px"
              },
              "spacing": {
                      "stack-sm": "8px",
                      "gutter": "24px",
                      "stack-md": "16px",
                      "inset-squish": "12px 20px",
                      "stack-lg": "32px",
                      "section": "96px"
              },
              "fontFamily": {
                      "body-md": ["Inter"],
                      "code": ["JetBrains Mono"],
                      "display-lg": ["Newsreader"],
                      "headline-md": ["Newsreader"],
                      "body-lg": ["Inter"],
                      "ui-label": ["Inter"],
                      "display-xl": ["Newsreader"]
              },
              "fontSize": {
                      "body-md": ["16px", {"lineHeight": "1.5", "fontWeight": "400"}],
                      "code": ["14px", {"lineHeight": "1.6", "fontWeight": "400"}],
                      "display-lg": ["48px", {"lineHeight": "1.15", "letterSpacing": "-0.02em", "fontWeight": "400"}],
                      "headline-md": ["32px", {"lineHeight": "1.2", "letterSpacing": "-0.01em", "fontWeight": "400"}],
                      "body-lg": ["18px", {"lineHeight": "1.6", "fontWeight": "400"}],
                      "ui-label": ["14px", {"lineHeight": "1", "letterSpacing": "0.02em", "fontWeight": "500"}],
                      "display-xl": ["64px", {"lineHeight": "1.1", "letterSpacing": "-0.03em", "fontWeight": "400"}]
              }
      },
          },
        }
      </script>
<style>
        .material-symbols-outlined {
          font-variation-settings: 'FILL' 0, 'wght' 400, 'GRAD' 0, 'opsz' 24;
        }
        .material-symbols-outlined.fill {
          font-variation-settings: 'FILL' 1, 'wght' 400, 'GRAD' 0, 'opsz' 24;
        }
      </style>
</head>
<body class="bg-background text-on-background font-body-md min-h-screen flex flex-col pb-16">
<!-- TopNavBar -->
<header class="fixed top-0 w-full z-50 flex justify-between items-center px-gutter h-16 max-w-7xl mx-auto bg-surface dark:bg-inverse-surface border-b border-outline-variant dark:border-outline flat no shadows">
<div class="flex items-center gap-8">
<h1 class="font-headline-md text-headline-md font-bold text-primary dark:text-inverse-primary">形态复盘引擎</h1>
<nav class="hidden md:flex gap-6 font-body-md text-body-md">
<a class="text-primary dark:text-inverse-primary border-b-2 border-primary dark:border-inverse-primary pb-1 opacity-80 transition-all duration-200" href="#">控制中心</a>
<a class="text-on-surface-variant dark:text-surface-variant hover:text-primary dark:hover:text-inverse-primary transition-colors" href="#">形态匹配</a>
<a class="text-on-surface-variant dark:text-surface-variant hover:text-primary dark:hover:text-inverse-primary transition-colors" href="#">数据管理</a>
<a class="text-on-surface-variant dark:text-surface-variant hover:text-primary dark:hover:text-inverse-primary transition-colors" href="#">报告库</a>
</nav>
</div>
<div class="flex items-center gap-4 text-primary dark:text-inverse-primary">
<button class="hover:text-primary dark:hover:text-inverse-primary transition-colors"><span class="material-symbols-outlined">settings</span></button>
<button class="hover:text-primary dark:hover:text-inverse-primary transition-colors"><span class="material-symbols-outlined">account_circle</span></button>
</div>
</header>
<!-- Main Content Canvas -->
<main class="flex-grow pt-section px-gutter max-w-7xl mx-auto w-full">
<!-- Hero Header -->
<div class="mb-section text-center md:text-left">
<h2 class="font-display-lg text-display-lg text-on-background mb-4">引擎控制中心</h2>
<p class="font-body-lg text-body-lg text-on-surface-variant max-w-2xl">Manage and monitor your pattern backtest engines across different market environments.</p>
</div>
<!-- Quick Actions Band -->
<div class="bg-primary-container text-on-primary-container rounded-lg p-inset-squish mb-stack-lg flex flex-col sm:flex-row justify-between items-center gap-4 border border-outline-variant">
<div class="font-ui-label text-ui-label">Global Controls</div>
<div class="flex gap-4">
<button class="bg-primary text-on-primary px-4 py-2 rounded font-ui-label text-ui-label hover:bg-surface-tint transition-colors flex items-center gap-2">
<span class="material-symbols-outlined text-[18px]">play_arrow</span> All Start
                </button>
<button class="bg-transparent border border-on-primary-container text-on-primary-container px-4 py-2 rounded font-ui-label text-ui-label hover:bg-on-primary-container hover:text-primary-container transition-colors flex items-center gap-2">
<span class="material-symbols-outlined text-[18px]">stop</span> All Stop
                </button>
</div>
</div>
<!-- Market Cards Grid -->
<div class="grid grid-cols-1 md:grid-cols-2 gap-stack-lg mb-section">
<!-- Card A: A股引擎 -->
<div class="bg-surface-container rounded-lg p-gutter border border-outline-variant hover:border-outline transition-colors group">
<div class="flex justify-between items-start mb-stack-md">
<div>
<h3 class="font-headline-md text-headline-md text-on-surface flex items-center gap-2">
                            A股引擎
                            <span class="inline-flex h-3 w-3 rounded-full bg-primary-container"></span>
</h3>
<div class="font-ui-label text-ui-label text-on-surface-variant mt-2 flex items-center gap-1" title="API Endpoint: http://localhost:5000/api/v1/">
<span class="material-symbols-outlined text-[16px]">link</span> Port: 5000
                        </div>
</div>
<div class="font-ui-label text-ui-label bg-tertiary-fixed text-on-tertiary-fixed px-2 py-1 rounded">
                        运行中
                    </div>
</div>
<div class="bg-inverse-surface rounded p-stack-sm mb-stack-md font-code text-code text-inverse-on-surface">
                    &gt; Status: Ready<br/>
                    &gt; Last Sync: 2 mins ago<br/>
                    &gt; Market Data: Connected
                </div>
<div class="flex gap-4 pt-stack-sm border-t border-outline-variant">
<button class="flex-1 bg-surface-variant text-on-surface-variant px-4 py-2 rounded font-ui-label text-ui-label opacity-50 cursor-not-allowed">
                        Start
                    </button>
<button class="flex-1 border border-primary text-primary px-4 py-2 rounded font-ui-label text-ui-label hover:bg-primary-container hover:text-on-primary-container transition-colors">
                        Stop
                    </button>
</div>
</div>
<!-- Card B: 美股引擎 -->
<div class="bg-surface-container rounded-lg p-gutter border border-outline-variant hover:border-outline transition-colors">
<div class="flex justify-between items-start mb-stack-md">
<div>
<h3 class="font-headline-md text-headline-md text-on-surface flex items-center gap-2">
                            美股引擎
                            <span class="inline-flex h-3 w-3 rounded-full bg-surface-variant"></span>
</h3>
<div class="font-ui-label text-ui-label text-on-surface-variant mt-2 flex items-center gap-1" title="API Endpoint: http://localhost:5001/api/v1/">
<span class="material-symbols-outlined text-[16px]">link</span> Port: 5001
                        </div>
</div>
<div class="font-ui-label text-ui-label bg-surface-variant text-on-surface-variant px-2 py-1 rounded">
                        停止
                    </div>
</div>
<div class="bg-inverse-surface rounded p-stack-sm mb-stack-md font-code text-code text-inverse-on-surface opacity-75">
                    &gt; Status: Offline<br/>
                    &gt; Last Sync: --<br/>
                    &gt; Market Data: Disconnected
                </div>
<div class="flex gap-4 pt-stack-sm border-t border-outline-variant">
<button class="flex-1 bg-primary text-on-primary px-4 py-2 rounded font-ui-label text-ui-label hover:bg-surface-tint transition-colors">
                        Start
                    </button>
<button class="flex-1 border border-outline-variant text-on-surface-variant px-4 py-2 rounded font-ui-label text-ui-label opacity-50 cursor-not-allowed">
                        Stop
                    </button>
</div>
</div>
</div>
</main>
<!-- BottomNavBar -->
<footer class="fixed bottom-0 w-full z-50 flex items-center px-4 space-x-6 h-10 bg-inverse-surface dark:bg-surface-container-lowest border-t-0 shadow-sm transition-opacity duration-150">
<div class="text-primary-fixed-dim flex items-center gap-2 font-code text-code hover:text-on-primary-fixed">
<span class="material-symbols-outlined text-[18px]">check_circle</span>
            就绪
        </div>
<div class="text-surface-variant flex items-center gap-2 font-code text-code hover:text-on-primary-fixed">
<span class="material-symbols-outlined text-[18px]">play_arrow</span>
            A股: 运行中
        </div>
<div class="text-surface-variant flex items-center gap-2 font-code text-code hover:text-on-primary-fixed">
<span class="material-symbols-outlined text-[18px]">stop</span>
            美股: 停止
        </div>
<div class="text-surface-variant flex items-center gap-2 font-code text-code ml-auto hover:text-on-primary-fixed">
<span class="material-symbols-outlined text-[18px]">terminal</span>
            日志
        </div>
</footer>
</body></html>