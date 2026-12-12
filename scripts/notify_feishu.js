/**
 * notify_feishu.js — cx-auto 飞书自定义机器人卡片推送
 *
 * 用法：node scripts/notify_feishu.js "消息文本"
 *   消息文本由 workflow 从 /tmp/push-message.txt 读取（内容是否推送
 *   由账本层决策，文件为空时 workflow 侧静默跳过）。
 *
 * env：
 *   FS_WEBHOOK   — 飞书 webhook（未设置则静默退出 0）
 *   NOTIFY_TITLE — 卡片标题后缀（cx-auto）
 *   NOTIFY_KIND  — 卡头样式（cx = 🎓 刷课助手）
 *   GITHUB_REPOSITORY / GITHUB_RUN_ID — Actions 自动注入，生成「查看运行日志」按钮
 */
const http = require('http');
const https = require('https');

// 脱敏：消息文本来自 Actions 日志环境，防御性洗掉可能混入的密钥/Cookie 片段
const REDACT_PATTERNS = [
    /(access_token=)[^&\s"']+/g,
    /(Bearer\s+)[A-Za-z0-9._\-]+/g,
    /(sk-)[A-Za-z0-9]{8,}/g,
    /(ghp_)[A-Za-z0-9]{8,}/g,
    /((?:password|passwd|pwd|api_key|apikey|token|secret)["']?\s*[:=]\s*["']?)[^\s&"',}]+/gi,
    /((?:Cookie|Set-Cookie|JSESSIONID|_uid|UID|uf|_d|vc3|fid|unam|route)["']?\s*[:=]\s*["']?)[^\s&"',}]+/gi,
    /(cookie["']?\s*[:=]\s*["']?)[^\n"']+/gi,
];

function redact(s) {
    let t = String(s == null ? '' : s);
    for (const re of REDACT_PATTERNS) t = t.replace(re, '$1***');
    return t;
}

const webhook = process.env.FS_WEBHOOK;
const title = process.env.NOTIFY_TITLE || 'cx-auto';
const kind = process.env.NOTIFY_KIND || 'cx';
const repo = process.env.GITHUB_REPOSITORY || '';
const runId = process.env.GITHUB_RUN_ID || '';

const HEADERS = {
    cx: { emoji: '🎓', name: '刷课助手', color: 'green' },
};
const h = HEADERS[kind] || { emoji: '💌', name: '通知', color: 'blue' };

if (!webhook) {
    console.log('[feishu] 未配置 FS_WEBHOOK，跳过推送');
    process.exit(0);
}

function buildCard(text) {
    const elements = [{ tag: 'div', text: { tag: 'lark_md', content: text } }];
    if (repo && runId) {
        elements.push({
            tag: 'action',
            actions: [{
                tag: 'button',
                text: { tag: 'plain_text', content: '📋 查看运行日志' },
                url: `https://github.com/${repo}/actions/runs/${runId}`,
                type: 'primary'
            }]
        });
    }
    return {
        msg_type: 'interactive',
        card: {
            config: { wide_screen_mode: true },
            header: {
                title: { tag: 'plain_text', content: `${h.emoji} ${h.name} · ${title}` },
                template: h.color
            },
            elements
        }
    };
}

// 发送：卡片发送失败退回纯文本重发，推送不能因卡片 schema 问题整个丢掉
function post(p, done) {
    const data = JSON.stringify(p);
    const parsed = new URL(webhook);
    // 按 webhook 协议选模块并带上显式端口——生产飞书是 https(443)，
    // 自建 http 代理或本地 mock 时旧实现强制 https+443 会连不上
    const lib = parsed.protocol === 'http:' ? http : https;
    const req = lib.request({
        hostname: parsed.hostname,
        port: parsed.port || (parsed.protocol === 'http:' ? 80 : 443),
        path: parsed.pathname + parsed.search,
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(data) }
    }, (res) => {
        let body = '';
        res.on('data', (chunk) => body += chunk);
        res.on('end', () => {
            let ok = false;
            if (res.statusCode === 200) {
                try {
                    const result = JSON.parse(body);
                    ok = (result.code === 0 || result.StatusCode === 0);
                } catch { ok = false; }
            }
            if (ok) {
                console.log('[feishu] ✅ 推送成功');
            } else {
                console.log(`[feishu] ⚠️ 推送返回 HTTP ${res.statusCode}:`, body);
            }
            done(ok);
        });
    });
    req.on('error', (e) => {
        console.log('[feishu] ❌ 请求错误:', e.message);
        done(false);
    });
    req.write(data);
    req.end();
}

const text = redact(process.argv[2] || '');
post(buildCard(text), (ok) => {
    if (!ok) {
        console.log('[feishu] 卡片发送失败，退回纯文本重发');
        post({ msg_type: 'text', content: { text } }, () => {});
    }
});
