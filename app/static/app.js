/* 千问眼镜助手 - 对话首页 + 页签状态点亮 + 语音测试连接 */
const state = {
  status: null,
  engines: [],
  routing: null,
  notifiers: null,
  qqStatus: null,
  qqConfig: null,
  qqContacts: { friends: [], groups: [] },
  tasks: [],
  selectedTaskId: null,
  liveLogs: {},
  editingRuleIndex: -1,
  wizardData: null,
  wizardTimer: null,
  testConnTimer: null,
  qqTimer: null,
  weixinTimer: null,
  weixinStatus: null,
  activeLogKind: "tasks",
  pendingFiles: [],
  lightboxCtx: null,
};

const PAGE_TITLES = {
  chat: "对话记录",
  glasses: "眼镜接入",
  computer: "控制电脑",
  notify: "信息通知",
  settings: "设置",
};

const TOOL_STYLES = {
  workbuddy: { bg: "linear-gradient(135deg,#0ea5e9,#2563eb)", icon: "腾" },
  doubao: { bg: "linear-gradient(135deg,#3b82f6,#6366f1)", icon: "豆" },
  qwen: { bg: "linear-gradient(135deg,#6366f1,#8b5cf6)", icon: "千" },
  codex: { bg: "linear-gradient(135deg,#10b981,#059669)", icon: "CX" },
  agy: { bg: "linear-gradient(135deg,#f59e0b,#ef4444)", icon: "AG" },
};

const OFFICIAL_LINKS = {
  qwen_device_home: { url: "https://device.qianwen.com/", label: "千问 AI 硬件开放平台" },
  qwen_device_manage: { url: "https://device.qianwen.com/aistudio/device-manage", label: "千问设备管理（扫码绑定眼镜）" },
  qwen_mcp_plugin: { url: "https://device.qianwen.com/aistudio/mcp-plugin", label: "千问 MCP 插件管理" },
  qwen_skill_dev: { url: "https://device.qianwen.com/aistudio/skill-dev", label: "千问创建应用 / 上传 Skill" },
  qwen_skill_list: { url: "https://device.qianwen.com/aistudio/skill-list", label: "千问应用管理" },
  qwen_device_log: { url: "https://device.qianwen.com/aistudio/device-log", label: "千问真机调试日志" },
  qwen_api_plugin: { url: "https://device.qianwen.com/aistudio/api-plugin", label: "千问 API 插件管理" },
  bailian_key: { url: "https://bailian.console.aliyun.com/?apiKey=1#/api-key", label: "阿里云百炼 API Key 页面" },
  qq_download: { url: "https://im.qq.com/pcqq/", label: "QQ 电脑版官网下载" },
  napcat_releases: { url: "https://github.com/NapNeko/NapCatQQ/releases", label: "NapCat 发布页" },
  pushplus: { url: "https://www.pushplus.plus/", label: "PushPlus 官网", btn: "🌐 前往获取 PushPlus Token ↗" },
  serverchan: { url: "https://sct.ftqq.com/", label: "Server酱 官网", btn: "🌐 前往获取 Server酱 SendKey ↗" },
  wecom: { url: "https://developer.work.weixin.qq.com/document/path/91770", label: "企业微信机器人指引", btn: "🌐 查看企业微信机器人开通指引 ↗" },
  wxpusher: { url: "https://wxpusher.zjiecode.com/admin/", label: "WxPusher 后台", btn: "🌐 前往 WxPusher 后台获取 ↗" },
  dingtalk_bot: { url: "https://open.dingtalk.com/document/robots/custom-robot-access", label: "钉钉机器人说明" },
  feishu_bot: { url: "https://open.feishu.cn/document/client-docs/bot-v3/add-custom-bot", label: "飞书机器人说明" },
  cf_zero_trust: { url: "https://one.dash.cloudflare.com/", label: "Cloudflare 零信任控制台" },
};

function esc(s) {
  return String(s ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function fmtTime(ts) {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  return d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function formatBytes(bytes) {
  const n = Number(bytes || 0);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}

function fileTypeIcon(filename) {
  const ext = (String(filename || "").split(".").pop() || "").toLowerCase();
  if (["pdf"].includes(ext)) return "📕";
  if (["doc", "docx", "txt", "md", "rtf"].includes(ext)) return "📄";
  if (["xls", "xlsx", "csv"].includes(ext)) return "📊";
  if (["ppt", "pptx"].includes(ext)) return "📽️";
  if (["zip", "rar", "7z", "tar", "gz"].includes(ext)) return "📦";
  if (["mp4", "mov", "webm"].includes(ext)) return "🎬";
  if (["mp3", "wav", "m4a", "ogg"].includes(ext)) return "🎵";
  if (["json", "xml", "html", "htm"].includes(ext)) return "🧾";
  return "📎";
}

function readFileAsBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result || "");
      const idx = result.indexOf(",");
      resolve(idx >= 0 ? result.slice(idx + 1) : result);
    };
    reader.onerror = () => reject(new Error(`读取文件失败: ${file.name}`));
    reader.readAsDataURL(file);
  });
}

function toast(msg, kind = "ok") {
  const box = document.getElementById("toastContainer");
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 3500);
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  const text = await res.text();
  let data = {};
  try { data = JSON.parse(text); } catch { data = { raw: text }; }
  if (!res.ok) throw new Error(data.error || data.reply || data.message || `请求失败 (${res.status})`);
  return data;
}

function copyText(text, label = "内容") {
  navigator.clipboard.writeText(text).then(
    () => toast(`已复制${label}`),
    () => toast("复制失败，请手动复制", "err")
  );
}

async function openExternalUrl(url, label = "网页") {
  try {
    await api("/api/system/open-url", { method: "POST", body: JSON.stringify({ url }) });
    toast(`已在默认浏览器打开${label}`);
  } catch (e) {
    toast(e.message, "err");
  }
}

function switchPage(pageId) {
  document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.page === pageId));
  document.querySelectorAll(".page").forEach((p) => p.classList.toggle("active", p.id === `page-${pageId}`));
  document.getElementById("pageTitle").textContent = PAGE_TITLES[pageId] || pageId;

  if (state.qqTimer) {
    clearInterval(state.qqTimer);
    state.qqTimer = null;
  }
  if (state.weixinTimer) {
    clearInterval(state.weixinTimer);
    state.weixinTimer = null;
  }

  if (pageId === "chat") loadChatPage();
  if (pageId === "glasses") loadGlassesPage();
  if (pageId === "computer") loadComputerPage();
  if (pageId === "notify") loadNotifyPage();
  if (pageId === "settings") loadSettingsPage();
}

window.switchPage = switchPage;

async function refreshGlobalStatus() {
  try {
    const st = await api("/api/status");
    state.status = st;
    if (st.ui?.theme) document.body.dataset.theme = st.ui.theme;

    const glassesOk = Boolean(st.glasses?.connected);
    const toolsOk = (st.engines_enabled || 0) > 0;

    // 侧边栏「眼镜接入」图标与状态文字点亮
    const gIcon = document.getElementById("navGlassesIcon");
    const gTxt = document.getElementById("navGlassesStatus");
    gIcon.className = `nav-icon ${glassesOk ? "lit lit-active" : "dimmed"}`;
    gTxt.className = `nav-sub-status ${glassesOk ? "online" : "offline"}`;
    gTxt.textContent = glassesOk ? "已接入" : "尚未接入";

    // 侧边栏「控制电脑」图标与状态文字点亮
    const cIcon = document.getElementById("navComputerIcon");
    const cTxt = document.getElementById("navComputerStatus");
    cIcon.className = `nav-icon ${toolsOk ? "lit lit-active" : "dimmed"}`;
    cTxt.className = `nav-sub-status ${toolsOk ? "online" : "offline"}`;
    cTxt.textContent = toolsOk ? `已选 ${st.engines_enabled} 个` : "尚未接入";

    // 顶部状态胶囊
    const pGlasses = document.getElementById("pillGlasses");
    pGlasses.textContent = glassesOk ? "眼镜 已接入" : "眼镜 尚未接入";
    pGlasses.className = `pill ${glassesOk ? "ok" : "warn"}`;

    const pTools = document.getElementById("pillTools");
    pTools.textContent = toolsOk ? `电脑 已选 ${st.engines_enabled} 个` : "电脑 尚未接入";
    pTools.className = `pill ${toolsOk ? "ok" : "warn"}`;

    const pQQ = document.getElementById("pillQQ");
    if (st.weixin?.bound) {
      pQQ.textContent = "微信官方 已绑定";
      pQQ.className = "pill ok";
    } else if (st.qq?.online) {
      pQQ.textContent = `QQ: ${st.qq.nickname || st.qq.uin}`;
      pQQ.className = "pill ok";
    } else {
      pQQ.textContent = "微信/QQ 未绑定";
      pQQ.className = "pill";
    }

    const pNot = document.getElementById("pillNotify");
    pNot.textContent = `通知 ${st.enabled_notifiers.length} 开启`;
    pNot.className = `pill ${st.enabled_notifiers.length > 0 ? "ok" : "warn"}`;

    return st;
  } catch {
    return null;
  }
}

/* ================= 1. 对话记录（默认首页） ================= */
const SOURCE_LABELS = {
  glasses_http: "🕶️ 千问眼镜",
  glasses_mcp: "🕶️ 千问眼镜 (MCP)",
  glasses_openai: "🕶️ 千问眼镜",
  glasses_test: "🕶️ 千问眼镜（连接测试）",
  desktop_chat: "💬 电脑输入",
  desktop_simulator: "💬 电脑输入",
  retry: "🔁 重新执行",
};

const STATUS_BADGES = {
  queued: `<span class="badge badge-primary">排队中</span>`,
  running: `<span class="badge badge-primary">⏳ 处理中...</span>`,
  succeeded: `<span class="badge badge-green">✓ 已完成</span>`,
  partial: `<span class="badge badge-amber">部分完成</span>`,
  failed: `<span class="badge badge-red">✕ 处理失败</span>`,
  timeout: `<span class="badge badge-amber">⏱️ 超时</span>`,
  cancelled: `<span class="badge badge-gray">已停止</span>`,
};

async function loadChatPage() {
  const [st, tData] = await Promise.all([refreshGlobalStatus(), api("/api/tasks?limit=50")]);
  state.tasks = tData.tasks || [];
  renderChatGuide(st);
  renderChatMessages(true);
}

function renderChatGuide(st) {
  const banner = document.getElementById("chatGuideBanner");
  if (!st) return;
  const gOk = Boolean(st.glasses?.connected);
  const cOk = (st.engines_enabled || 0) > 0;
  if (gOk && cOk) {
    banner.classList.add("hidden");
    return;
  }
  const missing = [];
  if (!gOk) missing.push("千问眼镜尚未接入");
  if (!cOk) missing.push("尚未选择控制电脑的 AI 工具");
  banner.classList.remove("hidden");
  banner.innerHTML = `
    <div><strong>准备提醒：</strong>${missing.join("，")}</div>
    <div class="row-gap">
      ${!gOk ? `<button class="btn btn-primary btn-sm" onclick="switchPage('glasses')">去接入眼镜 →</button>` : ""}
      ${!cOk ? `<button class="btn btn-secondary btn-sm" onclick="switchPage('computer')">去选电脑工具 →</button>` : ""}
    </div>
  `;
}

function renderAttachmentList(taskId, attachments) {
  const list = (attachments || []).filter(Boolean);
  if (!list.length) return "";
  const images = list.filter((a) => a.kind === "image");
  const files = list.filter((a) => a.kind !== "image");

  const imgHtml = images.length
    ? `<div class="chat-image-grid">${images
        .map(
          (a) => `
          <div class="chat-img-card">
            <img class="chat-img-preview" src="${esc(a.url)}" alt="${esc(a.filename)}" loading="lazy"
                 onclick="openImageLightbox('${esc(taskId)}','${esc(a.id)}','${esc(a.url)}','${esc(a.download_url)}','${esc(a.filename)}')" />
            <div class="chat-img-foot">
              <span class="chat-att-name" title="${esc(a.filename)}">${esc(a.filename)}</span>
              <div class="row-gap">
                <a class="tiny-link" href="${esc(a.download_url)}" download="${esc(a.filename)}" title="下载">⬇️</a>
                <button class="tiny-link" onclick="sendAttachmentToWeixin('${esc(taskId)}','${esc(a.id)}')" title="发送到微信">💚 发微信</button>
                <button class="tiny-link" onclick="openAttachmentFolder('${esc(taskId)}','${esc(a.id)}')" title="打开文件位置">📂</button>
              </div>
            </div>
          </div>`
        )
        .join("")}</div>`
    : "";

  const fileHtml = files.length
    ? `<div class="chat-file-list">${files
        .map(
          (a) => `
          <div class="chat-file-card">
            <span class="chat-file-icon">${fileTypeIcon(a.filename)}</span>
            <div class="chat-file-info">
              <div class="chat-att-name" title="${esc(a.filename)}">${esc(a.filename)}</div>
              <div class="muted">${formatBytes(a.size_bytes)}</div>
            </div>
            <div class="row-gap">
              <a class="btn btn-secondary btn-sm" href="${esc(a.download_url)}" download="${esc(a.filename)}">⬇️ 下载</a>
              <button class="btn btn-secondary btn-sm" onclick="sendAttachmentToWeixin('${esc(taskId)}','${esc(a.id)}')">💚 发微信</button>
              <button class="btn btn-ghost btn-sm" onclick="openAttachmentFolder('${esc(taskId)}','${esc(a.id)}')" title="打开文件位置">📂</button>
            </div>
          </div>`
        )
        .join("")}</div>`
    : "";

  return `<div class="chat-attachments">${imgHtml}${fileHtml}</div>`;
}

window.openImageLightbox = function (taskId, attId, url, downloadUrl, filename) {
  state.lightboxCtx = { taskId, attId, url, downloadUrl, filename };
  document.getElementById("lightboxTitle").textContent = filename || "图片预览";
  document.getElementById("lightboxImg").src = url;
  const dl = document.getElementById("lightboxDownloadLink");
  dl.href = downloadUrl || url;
  dl.setAttribute("download", filename || "image.png");
  document.getElementById("imageLightboxModal").classList.remove("hidden");
};

window.closeImageLightbox = function () {
  document.getElementById("imageLightboxModal").classList.add("hidden");
  document.getElementById("lightboxImg").src = "";
  state.lightboxCtx = null;
};

window.sendAttachmentToWeixin = async function (taskId, attId) {
  try {
    toast("正在上传并发送到微信...");
    const r = await api(`/api/tasks/${encodeURIComponent(taskId)}/attachments/${encodeURIComponent(attId)}/send-weixin`, {
      method: "POST",
    });
    toast(r.detail || (r.ok ? "已发送到微信" : "发送失败"), r.ok ? "ok" : "err");
  } catch (e) {
    toast(e.message, "err");
  }
};

window.openAttachmentFolder = async function (taskId, attId) {
  try {
    await api(`/api/tasks/${encodeURIComponent(taskId)}/attachments/${encodeURIComponent(attId)}/open-folder`, {
      method: "POST",
    });
  } catch (e) {
    toast(e.message, "err");
  }
};

function renderPendingChatFiles() {
  const box = document.getElementById("chatPendingFiles");
  if (!box) return;
  if (!state.pendingFiles.length) {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  box.classList.remove("hidden");
  box.innerHTML = state.pendingFiles
    .map(
      (f, idx) => `
      <span class="pending-file-chip">
        ${fileTypeIcon(f.filename)} ${esc(f.filename)} <span class="muted">(${formatBytes(f.size)})</span>
        <button type="button" onclick="removePendingChatFile(${idx})" title="移除">×</button>
      </span>`
    )
    .join("");
}

window.removePendingChatFile = function (idx) {
  state.pendingFiles.splice(idx, 1);
  renderPendingChatFiles();
};

function renderChatMessages(scrollBottom = false) {
  const box = document.getElementById("chatMessages");
  if (!state.tasks.length) {
    box.innerHTML = `
      <div class="chat-empty">
        <div style="font-size:40px">💬</div>
        <h3>等待千问眼镜发来第一条消息</h3>
        <p class="muted">戴上眼镜说出你的要求，或直接在下方输入框发一句话试一试，每一步处理进度都会在这里实时对话展示。</p>
        <div class="row-gap mt-12" style="justify-content:center">
          <button class="btn btn-primary btn-sm" onclick="switchPage('glasses')">🕶️ 眼镜接入与测试</button>
          <button class="btn btn-secondary btn-sm" onclick="switchPage('computer')">💻 选择电脑工具</button>
        </div>
      </div>
    `;
    return;
  }

  // 时间正序显示（旧在上，最新在底部）
  const ordered = [...state.tasks].reverse();
  box.innerHTML = ordered
    .map((t) => {
      const srcLabel = SOURCE_LABELS[t.source] || "🕶️ 千问眼镜";
      const badge = STATUS_BADGES[t.status] || `<span class="badge badge-gray">${esc(t.status)}</span>`;
      const runs = t.runs || [];
      const engineChips = runs
        .map((r) => {
          const icon = r.status === "succeeded" ? "✓" : r.status === "running" ? "⏳" : "✕";
          return `<span class="bubble-cli-chip">${esc(r.engine_name)} ${icon}</span>`;
        })
        .join("");

      let bodyText = "";
      if (t.status === "running") {
        bodyText = state.liveLogs[t.id] || "正在调用电脑工具执行中，请稍候...";
      } else {
        bodyText = t.summary_text || (runs[0] && (runs[0].summary_text || runs[0].stdout_text || runs[0].stderr_text)) || "处理完成";
      }

      const notifyChips = (t.notify_logs || [])
        .map((n) => `<span class="badge ${n.success ? "badge-green" : "badge-red"}">${esc(n.channel_name)} ${n.success ? "✓" : "✕"}</span>`)
        .join("");

      const rawOutputs = runs
        .map((r) => `[${r.engine_name}]\n${r.stdout_text || r.stderr_text || ""}`)
        .filter((s) => s.trim())
        .join("\n\n");

      const allAtts = t.attachments || [];
      const inputAtts = allAtts.filter((a) => a.direction === "input");
      const outputAtts = allAtts.filter((a) => a.direction !== "input");

      return `
        <div class="chat-turn" data-tid="${esc(t.id)}">
          <div class="chat-row user">
            <div class="chat-meta">
              <span>${srcLabel}</span>
              ${t.matched_rule_name ? `<span class="badge badge-primary">${esc(t.matched_rule_name)}</span>` : ""}
              <span>${fmtTime(t.created_at)}</span>
            </div>
            <div class="bubble bubble-user">
              <div>${esc(t.raw_instruction)}</div>
              ${renderAttachmentList(t.id, inputAtts)}
            </div>
          </div>

          <div class="chat-row assistant">
            <div class="chat-meta">
              <span>🤖 电脑助手</span>
              ${badge}
              ${engineChips}
            </div>
            <div class="bubble bubble-assistant">
              ${t.ack_text ? `<div class="bubble-ack">🗣️ 眼镜已播报：${esc(t.ack_text)}</div>` : ""}
              <div class="bubble-result">${esc(bodyText)}</div>
              ${renderAttachmentList(t.id, outputAtts)}
              ${
                rawOutputs && t.status !== "running"
                  ? `<details class="mt-8"><summary class="muted link-summary">展开完整运行输出</summary><pre class="terminal-box">${esc(rawOutputs)}</pre></details>`
                  : ""
              }
              <div class="bubble-footer">
                <div class="row-gap">${notifyChips}</div>
                <div class="row-gap">
                  ${t.status === "running" ? `<button class="btn btn-ghost btn-sm danger-text" onclick="chatCancelTask('${esc(t.id)}')">停止</button>` : ""}
                  <button class="btn btn-ghost btn-sm" onclick="chatRetryTask('${esc(t.id)}')">🔁 重试</button>
                </div>
              </div>
            </div>
          </div>
        </div>
      `;
    })
    .join("");

  if (scrollBottom) {
    box.scrollTop = box.scrollHeight;
  }
}

window.chatCancelTask = async function (tid) {
  await api(`/api/tasks/${encodeURIComponent(tid)}/cancel`, { method: "POST" });
  toast("已请求停止任务");
};

window.chatRetryTask = async function (tid) {
  const res = await api(`/api/tasks/${encodeURIComponent(tid)}/retry`, { method: "POST" });
  if (!res.accepted) toast(res.reply, "err");
  else toast("已重新开始处理");
  loadChatPage();
};

async function sendChatMessage() {
  const input = document.getElementById("chatInput");
  const text = input.value.trim();
  const attachments = state.pendingFiles.map((f) => ({
    filename: f.filename,
    mime_type: f.mime_type,
    data_base64: f.data_base64,
  }));
  if (!text && !attachments.length) return;
  input.value = "";
  state.pendingFiles = [];
  renderPendingChatFiles();
  try {
    const res = await api("/api/simulate", {
      method: "POST",
      body: JSON.stringify({ instruction: text, attachments }),
    });
    if (!res.accepted) {
      toast(res.reply, "err");
    }
    await loadChatPage();
  } catch (e) {
    toast(e.message, "err");
  }
}

async function sendDirectFileToWeixin(file) {
  if (!file) return;
  if (file.size > 25 * 1024 * 1024) {
    toast(`文件 ${file.name} 超过 25 MB 浏览器直传限制`, "err");
    return;
  }
  try {
    toast(`正在发送 ${file.name} 到微信...`);
    const data_base64 = await readFileAsBase64(file);
    const res = await api("/api/weixin/send-media", {
      method: "POST",
      body: JSON.stringify({
        filename: file.name,
        mime_type: file.type || "",
        data_base64,
      }),
    });
    toast(res.detail || (res.ok ? "发送成功" : "发送失败"), res.ok ? "ok" : "err");
  } catch (e) {
    toast(e.message, "err");
  }
}

/* ================= 2. 眼镜接入 ================= */
async function loadGlassesPage() {
  const [st, wiz] = await Promise.all([refreshGlobalStatus(), api("/api/wizard")]);
  state.wizardData = wiz;
  renderGlassesHero(st);
  const wakeInput = document.getElementById("glassesWakeName");
  const aliasInput = document.getElementById("glassesTriggerAliases");
  const skillPre = document.getElementById("glassesSkillPreview");
  if (wakeInput) wakeInput.value = wiz.wake_name || st?.glasses?.wake_name || "电脑助手";
  if (aliasInput) aliasInput.value = wiz.trigger_aliases ?? st?.glasses?.trigger_aliases ?? "使用电脑,发给电脑";
  if (skillPre) skillPre.textContent = wiz.skill_markdown || "";
}

function syncFixedTunnelFields() {
  const mode = document.getElementById("fixedTunnelMode")?.value || "quick";
  const dWrap = document.getElementById("fixedDomainWrap");
  const tWrap = document.getElementById("fixedTokenWrap");
  if (dWrap) dWrap.classList.toggle("hidden", mode === "quick");
  if (tWrap) tWrap.classList.toggle("hidden", mode !== "cf_named");
}

function renderGlassesHero(st) {
  if (!st) return;
  const connected = Boolean(st.glasses?.connected);
  const hero = document.getElementById("glassesHeroCard");
  const avatar = document.getElementById("glassesHeroAvatar");
  const badge = document.getElementById("glassesStateBadge");
  const desc = document.getElementById("glassesStateDesc");
  const resetBtn = document.getElementById("btnResetGlasses");

  hero.classList.toggle("connected", connected);
  avatar.className = `glasses-avatar ${connected ? "connected" : "offline"}`;

  const effUrl = st.effective_public_url || "";
  const driftBanner = document.getElementById("tunnelDriftBanner");
  const driftUrlCode = document.getElementById("driftNewUrlCode");
  if (driftBanner) driftBanner.classList.toggle("hidden", !Boolean(st.tunnel_url_changed));
  if (driftUrlCode) driftUrlCode.textContent = effUrl || "正在生成...";

  const curEp = document.getElementById("glassesCurrentEndpoint");
  if (curEp) curEp.textContent = effUrl ? `${effUrl}/mcp` : "尚未启动隧道";

  const modeBadge = document.getElementById("tunnelModeBadge");
  const isFixed = st.tunnel_mode === "fixed";
  if (modeBadge) {
    modeBadge.className = `badge ${isFixed ? "badge-green" : "badge-amber"}`;
    modeBadge.textContent = isFixed ? "🔒 永久固定模式" : "⚡ 临时体验模式（重启会变）";
  }

  const modeSel = document.getElementById("fixedTunnelMode");
  const pubInput = document.getElementById("fixedPublicUrl");
  const tokInput = document.getElementById("fixedCfToken");
  if (modeSel) {
    if (st.server?.cloudflare_tunnel_token) modeSel.value = "cf_named";
    else if (st.server?.public_base_url) modeSel.value = "custom";
    else modeSel.value = "quick";
    if (pubInput && document.activeElement !== pubInput) pubInput.value = st.server?.public_base_url || "";
    if (tokInput && document.activeElement !== tokInput) tokInput.value = st.server?.cloudflare_tunnel_token || "";
    syncFixedTunnelFields();
  }

  if (connected) {
    badge.className = "badge badge-green";
    badge.textContent = "✓ 已接入并点亮";
    const tStr = st.glasses?.last_connected_at ? `（最近连通：${fmtTime(st.glasses.last_connected_at)}）` : "";
    desc.textContent = `你的千问眼镜已经成功打通电脑！可随时在对话页面查看交互记录 ${tStr}`;
    resetBtn.classList.remove("hidden");
  } else {
    badge.className = "badge badge-gray";
    badge.textContent = "尚未接入";
    desc.textContent = "请先点击「立即接入」按指引配置千问平台，再点击「测试连接」对眼镜说一句口令即可点亮";
    resetBtn.classList.add("hidden");
  }
}

function renderPromptCards() {
  const box = document.getElementById("promptCardsList");
  const rules = state.routing?.rules || [];
  if (!rules.length) {
    box.innerHTML = `<div class="muted">还没有添加电脑端快捷规则。未命中规则时，电脑也会直接按你的原话执行；需要针对特定口信自动切换目录或套用模板时，点击右上角「添加处理规则」。</div>`;
    return;
  }
  box.innerHTML = "";
  rules.forEach((r, idx) => {
    const row = document.createElement("div");
    row.className = "prompt-card";
    row.innerHTML = `
      <div style="min-width:0;flex:1">
        <div class="row-gap">
          <strong>${esc(r.name || "处理规则")}</strong>
          <span class="badge badge-primary">包含：“${esc(r.keywords || "")}”</span>
        </div>
        <div class="muted" style="margin-top:6px">${esc((r.prompt_template || "{instruction}").replace("{instruction}", "…"))}</div>
      </div>
      <div class="row-gap">
        <label class="toggle-switch" title="开启或暂停此规则">
          <input type="checkbox" class="p-enable" ${r.enabled !== false ? "checked" : ""}>
          <span class="toggle-slider"></span>
        </label>
        <button class="btn btn-secondary btn-sm p-edit">编辑</button>
        <button class="btn btn-ghost btn-sm danger-text p-del">删除</button>
      </div>
    `;
    row.querySelector(".p-enable").addEventListener("change", async (ev) => {
      state.routing.rules[idx].enabled = ev.target.checked;
      await api("/api/routing", { method: "PUT", body: JSON.stringify({ routing: state.routing }) });
      toast(ev.target.checked ? "已开启规则" : "已暂停规则");
    });
    row.querySelector(".p-edit").addEventListener("click", () => openPromptModal(idx));
    row.querySelector(".p-del").addEventListener("click", async () => {
      state.routing.rules.splice(idx, 1);
      await api("/api/routing", { method: "PUT", body: JSON.stringify({ routing: state.routing }) });
      renderPromptCards();
      toast("已删除规则");
    });
    box.appendChild(row);
  });
}

function openPromptModal(idx = -1) {
  state.editingRuleIndex = idx;
  const r = idx >= 0 ? state.routing.rules[idx] : { name: "", keywords: "", prompt_template: "请帮我处理：{instruction}", workdir: "", match_type: "contains" };
  document.getElementById("promptModalTitle").textContent = idx >= 0 ? "编辑电脑端处理规则" : "添加电脑端处理规则";
  document.getElementById("pmName").value = r.name || "";
  document.getElementById("pmKeywords").value = r.keywords || "";
  document.getElementById("pmPrompt").value = r.prompt_template || "请帮我处理：{instruction}";
  document.getElementById("pmWorkdir").value = r.workdir || "";
  document.getElementById("pmMatchType").value = r.match_type || "contains";
  document.getElementById("promptModal").classList.remove("hidden");
}

async function openConnectWizard() {
  document.getElementById("connectModal").classList.remove("hidden");
  await pollWizardAutoPrepare();
  if (state.wizardTimer) clearInterval(state.wizardTimer);
  state.wizardTimer = setInterval(pollWizardAutoPrepare, 3000);
}

function closeConnectWizard() {
  document.getElementById("connectModal").classList.add("hidden");
  if (state.wizardTimer) {
    clearInterval(state.wizardTimer);
    state.wizardTimer = null;
  }
  loadGlassesPage();
}

async function pollWizardAutoPrepare() {
  try {
    const prep = await api("/api/glasses/auto-prepare", { method: "POST" });
    const wiz = await api("/api/wizard");
    state.wizardData = wiz;

    const box = document.getElementById("wizAutoStatus");
    if (prep.stage === "ready") {
      box.className = "auto-progress-box ready";
      box.textContent = `✅ 电脑公网连接通道已自动就绪 (${wiz.base_url})`;
      if (state.wizardTimer) {
        clearInterval(state.wizardTimer);
        state.wizardTimer = null;
      }
    } else if (prep.stage === "error") {
      box.className = "auto-progress-box err";
      box.textContent = `⚠️ 自动打通遇到网络限制：${prep.message}（千问平台不支持 localhost/内网 IP，可在「设置 → 高级选项」填入自有公网域名）`;
      if (state.wizardTimer) {
        clearInterval(state.wizardTimer);
        state.wizardTimer = null;
      }
    } else {
      box.className = "auto-progress-box";
      box.textContent = `⏳ ${prep.message}`;
    }

    document.getElementById("wizMcpJsonPreview").textContent = JSON.stringify(wiz.mcp_import_json || {}, null, 2);
    document.getElementById("wizSystemPrompt").textContent = wiz.skill_markdown || wiz.system_prompt || "";
    document.getElementById("wizAdvancedEndpoints").innerHTML = `
      <div><strong>当前公网服务地址：</strong><code>${esc(wiz.base_url)}</code></div>
      <div class="mt-4"><strong>MCP (Streamable HTTP)：</strong><code>${esc(wiz.endpoints.mcp_streamable)}</code></div>
      <div class="mt-4"><strong>MCP (SSE)：</strong><code>${esc(wiz.endpoints.mcp_sse)}</code></div>
      <div class="mt-4"><strong>鉴权密钥 (Bearer Token)：</strong><code>${esc(wiz.token || "未启用")}</code></div>
    `;
  } catch (e) {
    toast(e.message, "err");
  }
}

/* ---- 语音测试连接弹窗 ---- */
async function openTestConnectModal() {
  document.getElementById("testConnectModal").classList.remove("hidden");
  await startVoiceConnectionTest();
}

async function closeTestConnectModal() {
  document.getElementById("testConnectModal").classList.add("hidden");
  if (state.testConnTimer) {
    clearInterval(state.testConnTimer);
    state.testConnTimer = null;
  }
  try { await api("/api/glasses/connection-test/cancel", { method: "POST" }); } catch {}
  loadGlassesPage();
}

async function startVoiceConnectionTest() {
  document.getElementById("btnRetryConnTest").classList.add("hidden");
  document.getElementById("btnDoneGoChat").classList.add("hidden");
  document.getElementById("testResultBox").classList.add("hidden");
  document.getElementById("testPhraseCard").classList.remove("hidden");
  document.getElementById("testRadarRing").className = "radar-ring";
  document.getElementById("testStageTitle").textContent = "正在自动确认连接通道并监听眼镜...";

  // 自动确保公网隧道正在启动并同步最新状态
  await api("/api/glasses/auto-prepare", { method: "POST" }).catch(() => {});
  await refreshGlobalStatus();

  const st = await api("/api/glasses/connection-test/start", { method: "POST" });
  renderTestConnState(st);

  if (state.testConnTimer) clearInterval(state.testConnTimer);
  state.testConnTimer = setInterval(async () => {
    try {
      const [cur] = await Promise.all([api("/api/glasses/connection-test/status"), refreshGlobalStatus()]);
      renderTestConnState(cur);
    } catch {}
  }, 1500);
}

function renderTestConnState(st) {
  const ring = document.getElementById("testRadarRing");
  const title = document.getElementById("testStageTitle");
  const phraseTxt = document.getElementById("testPhraseText");
  const cdTxt = document.getElementById("testCountdownText");
  const resBox = document.getElementById("testResultBox");
  const driftWarn = document.getElementById("testDriftWarn");
  const driftCode = document.getElementById("testDriftUrlCode");

  if (st.phrase) phraseTxt.textContent = st.phrase;
  if (driftWarn) {
    const hasDrift = Boolean(state.status?.tunnel_url_changed);
    driftWarn.classList.toggle("hidden", !hasDrift || st.status === "passed");
    if (driftCode && state.status?.effective_public_url) {
      driftCode.textContent = state.status.effective_public_url;
    }
  }

  if (st.status === "passed") {
    ring.className = "radar-ring passed";
    ring.innerHTML = "<span>✅</span>";
    title.textContent = "测试成功！千问眼镜已与电脑接通";
    cdTxt.textContent = "眼镜端已收到成功播报，状态已点亮";
    resBox.classList.remove("hidden");
    resBox.innerHTML = `<strong>收到眼镜语音：</strong>${esc(st.received_text || st.phrase)}`;
    document.getElementById("btnDoneGoChat").classList.remove("hidden");
    document.getElementById("btnRetryConnTest").classList.remove("hidden");
    if (state.testConnTimer) {
      clearInterval(state.testConnTimer);
      state.testConnTimer = null;
    }
    refreshGlobalStatus();
    if (document.getElementById("page-glasses").classList.contains("active")) {
      renderGlassesHero(state.status);
    }
  } else if (st.status === "timeout") {
    ring.className = "radar-ring timeout";
    ring.innerHTML = "<span>⏱️</span>";
    title.textContent = "等待超时，暂未收到眼镜发来的消息";
    cdTxt.textContent = "请检查：1) 是否已在千问平台关联 MCP 插件并安装到设备；2) 电脑是否连上外网";
    document.getElementById("btnRetryConnTest").classList.remove("hidden");
    if (state.testConnTimer) {
      clearInterval(state.testConnTimer);
      state.testConnTimer = null;
    }
  } else {
    ring.className = "radar-ring";
    ring.innerHTML = "<span>🕶️</span>";
    title.textContent = "正在等待眼镜语音信号...";
    cdTxt.textContent = `剩余等待时间：${st.remaining_seconds || 0} 秒`;
  }
}

/* ================= 3. 控制电脑 ================= */
async function loadComputerPage() {
  const [eData, rData] = await Promise.all([api("/api/engines"), api("/api/routing")]);
  state.engines = eData.engines || [];
  state.routing = rData.routing;
  document.getElementById("defaultWorkdirText").textContent = state.routing.default_workdir || "当前程序目录";
  renderToolsGrid();
  renderPromptCards();
  refreshGlobalStatus();
}

function renderToolsGrid() {
  const grid = document.getElementById("toolsGrid");
  grid.innerHTML = "";
  for (const e of state.engines) {
    const installed = Boolean(e.installed);
    const style = TOOL_STYLES[e.id] || { bg: "linear-gradient(135deg,#64748b,#475569)", icon: (e.name || "C").slice(0, 1) };
    const card = document.createElement("div");
    card.className = `tool-card ${installed ? (e.enabled ? "selected" : "") : "not-installed"}`;

    const chinaBadge = e.category === "china_direct" ? `<span class="badge badge-primary">国内直连</span>` : "";

    card.innerHTML = `
      <div class="tool-head">
        <div class="tool-identity">
          <div class="tool-icon" style="background:${style.bg}">${esc(style.icon)}</div>
          <div>
            <div class="row-gap">
              <span class="tool-name">${esc(e.name)}</span>
              ${chinaBadge}
            </div>
            <div class="muted">${esc(e.description || "")}</div>
          </div>
        </div>
        <label class="toggle-switch" title="${installed ? "开启或关闭此工具" : "本机未检测到此软件"}">
          <input type="checkbox" class="tool-toggle" ${e.enabled ? "checked" : ""} ${!installed ? "disabled" : ""}>
          <span class="toggle-slider"></span>
        </label>
      </div>
      <div class="tool-foot">
        ${
          installed
            ? `<span class="badge badge-green">✓ 已安装</span><span class="muted">${esc(e.detection?.version || "可直接使用")}</span>`
            : `<span class="badge badge-gray">未安装</span>
               <div class="row-gap">
                 <button class="tiny-link btn-manual-locate">手动定位</button>
                 ${e.install_hint && !e.install_hint.includes("请前往") ? `<button class="btn btn-secondary btn-sm btn-copy-install">📋 复制安装命令</button>` : ""}
                 ${e.download_url ? `<button class="btn btn-secondary btn-sm btn-go-dl">前往官网 ↗</button>` : ""}
               </div>`
        }
      </div>
    `;

    card.querySelector(".tool-toggle").addEventListener("change", async (ev) => {
      const checked = ev.target.checked;
      const updated = state.engines.map((x) => (x.id === e.id ? { ...x, enabled: checked } : x));
      const res = await api("/api/engines", { method: "PUT", body: JSON.stringify({ engines: updated }) });
      state.engines = res.engines || [];
      renderToolsGrid();
      refreshGlobalStatus();
      toast(checked ? `已启用 ${e.name}` : `已关闭 ${e.name}`);
    });

    const cpBtn = card.querySelector(".btn-copy-install");
    if (cpBtn) cpBtn.addEventListener("click", () => copyText(e.install_hint, `${e.name} 安装命令（请在终端粘贴运行）`));

    const dlBtn = card.querySelector(".btn-go-dl");
    if (dlBtn) dlBtn.addEventListener("click", () => openExternalUrl(e.download_url, `${e.name} 官网`));

    const locBtn = card.querySelector(".btn-manual-locate");
    if (locBtn) {
      locBtn.addEventListener("click", async () => {
        const pick = await api("/api/system/pick-file", { method: "POST" });
        if (!pick.path) return;
        const updated = state.engines.map((x) => (x.id === e.id ? { ...x, custom_path: pick.path, enabled: true } : x));
        const res = await api("/api/engines", { method: "PUT", body: JSON.stringify({ engines: updated }) });
        state.engines = res.engines || [];
        renderToolsGrid();
        refreshGlobalStatus();
        if (res.rejected && res.rejected.length) toast("所选文件未能运行，请确认是否选对主程序", "err");
        else toast(`已识别并启用 ${e.name}`);
      });
    }
    grid.appendChild(card);
  }
}

/* ================= 4. 信息通知 ================= */
async function loadNotifyPage() {
  const [wxData, qqData, nData] = await Promise.all([
    api("/api/weixin/status"),
    api("/api/qq/status"),
    api("/api/notifiers"),
  ]);
  state.weixinStatus = wxData.status;
  state.qqStatus = qqData.status;
  state.qqConfig = qqData.config;
  state.notifiers = nData.notifiers;

  renderWeixinOfficialSection(wxData.status);
  renderWeComCard();
  renderQQSection(qqData.status, qqData.config);
  document.getElementById("toastEnabled").checked = Boolean(state.notifiers.windows_toast?.enabled);
  document.getElementById("glassesCbEnabled").checked = Boolean(state.notifiers.glasses_reserved?.enabled);
  document.getElementById("glassesCbUrl").value = state.notifiers.glasses_reserved?.callback_url || "";
  renderMoreNotifiers();
  refreshGlobalStatus();
}

function renderWeixinOfficialSection(st) {
  if (!st) return;
  document.getElementById("wxOfficialEnabled").checked = Boolean(st.enabled);
  const profile = document.getElementById("wxOfficialProfile");
  const btnLogin = document.getElementById("btnWxOfficialLogin");
  const btnLogout = document.getElementById("btnWxOfficialLogout");
  const qrBox = document.getElementById("wxOfficialQrBox");

  if (st.bound) {
    profile.innerHTML = `
      <div style="flex:1">
        <div class="row-gap"><strong>微信官方 Bot 已绑定</strong><span class="badge badge-green">● 已连通</span></div>
        <div class="muted">${esc(st.status_message)}</div>
      </div>
    `;
    qrBox.classList.add("hidden");
    btnLogin.classList.add("hidden");
    btnLogout.classList.remove("hidden");
    if (state.weixinTimer) { clearInterval(state.weixinTimer); state.weixinTimer = null; }
  } else if (st.logged_in) {
    profile.innerHTML = `
      <div style="flex:1">
        <div class="row-gap"><strong>已扫码，待发消息激活</strong><span class="badge badge-amber">⏳ 等待激活</span></div>
        <div class="muted">${esc(st.status_message)}</div>
      </div>
    `;
    qrBox.classList.add("hidden");
    btnLogin.classList.remove("hidden");
    btnLogin.textContent = "🔄 重新扫码";
    btnLogout.classList.remove("hidden");
  } else {
    profile.innerHTML = `
      <div style="flex:1">
        <strong>未接入微信官方 Bot</strong>
        <div class="muted">${esc(st.status_message || "点击下方「微信扫码接入」用手机微信扫一扫即可")}</div>
      </div>
    `;
    btnLogin.classList.remove("hidden");
    btnLogin.textContent = "📷 微信扫码接入";
    btnLogout.classList.add("hidden");
  }
}

async function startWeixinOfficialQr() {
  try {
    const res = await api("/api/weixin/qr-start", { method: "POST" });
    state.weixinStatus = res.status;
    renderWeixinOfficialSection(res.status);
    const qrBox = document.getElementById("wxOfficialQrBox");
    if (!res.ok) {
      toast(res.message || "获取二维码失败", "err");
      return;
    }
    qrBox.classList.remove("hidden");
    document.getElementById("wxOfficialQrImg").src = res.qr_image;
    document.getElementById("wxOfficialQrTip").textContent = res.message || "请用手机微信扫一扫";

    if (state.weixinTimer) clearInterval(state.weixinTimer);
    state.weixinTimer = setInterval(async () => {
      try {
        const stRes = await api("/api/weixin/qr-status");
        state.weixinStatus = stRes.status;
        if (stRes.stage === "confirmed") {
          clearInterval(state.weixinTimer);
          state.weixinTimer = null;
          renderWeixinOfficialSection(stRes.status);
          refreshGlobalStatus();
          toast("扫码成功！请在手机微信里给助手发一句“绑定”完成激活");
        } else if (stRes.stage === "expired") {
          clearInterval(state.weixinTimer);
          state.weixinTimer = null;
          document.getElementById("wxOfficialQrTip").textContent = "二维码已过期，请重新点击「微信扫码接入」";
        } else if (stRes.stage === "scaned") {
          document.getElementById("wxOfficialQrTip").textContent = "✅ 已扫描，请在手机微信上点击确认";
        }
      } catch {}
    }, 2200);
  } catch (e) {
    toast(e.message, "err");
  }
}

function renderWeComCard() {
  const w = state.notifiers?.wecom || {};
  document.getElementById("wecomEnabled").checked = Boolean(w.enabled);
  document.getElementById("wecomWebhookUrl").value = w.webhook_url || "";
}

function renderQQSection(st, cfg) {
  document.getElementById("qqNotifierEnabled").checked = Boolean(st.qq_notifier_enabled);
  document.getElementById("qqNotifySelf").checked = Boolean(cfg.notify_self);
  document.getElementById("qqMode").value = cfg.mode || "napcat_managed";
  document.getElementById("qqntPath").value = cfg.qqnt_path || st.qqnt_path || "";
  document.getElementById("qqRuntimeDir").value = cfg.runtime_dir || "";
  document.getElementById("qqOnebotPort").value = cfg.onebot_port || 3000;
  document.getElementById("qqOnebotToken").value = cfg.onebot_token || "";
  document.getElementById("qqAutoStart").checked = Boolean(cfg.auto_start_qq);

  const profile = document.getElementById("qqProfilePanel");
  const btnPick = document.getElementById("btnOpenQQTargetPicker");
  const btnStop = document.getElementById("btnStopQQ");
  const btnLogin = document.getElementById("btnQQQuickLogin");
  const summary = document.getElementById("qqTargetSummary");

  if (st.online && st.uin) {
    profile.innerHTML = `
      <img class="qq-avatar" src="${esc(st.avatar_url)}" alt="QQ头像" onerror="this.style.display='none'"/>
      <div>
        <div class="row-gap"><strong>${esc(st.nickname || st.uin)}</strong><span class="badge badge-green">● 在线</span></div>
        <div class="muted">QQ 号：${esc(st.uin)}</div>
      </div>
    `;
    document.getElementById("qqQrBox").classList.add("hidden");
    btnLogin.classList.add("hidden");
    btnPick.classList.remove("hidden");
    btnStop.classList.remove("hidden");
    summary.classList.remove("hidden");
    if (state.qqTimer) { clearInterval(state.qqTimer); state.qqTimer = null; }
  } else {
    profile.innerHTML = `
      <div style="flex:1">
        <strong>未登录 QQ</strong>
        <div class="muted">${esc(st.status_message || "点击下方「扫码登录 QQ」即可在本软件扫码")}</div>
      </div>
      ${!st.qqnt_installed && cfg.mode === "napcat_managed" ? `<button class="btn btn-secondary btn-sm" id="btnQQGoDownload">前往下载 QQ ↗</button>` : ""}
    `;
    const qqDlBtn = document.getElementById("btnQQGoDownload");
    if (qqDlBtn) qqDlBtn.addEventListener("click", () => openExternalUrl(OFFICIAL_LINKS.qq_download.url, OFFICIAL_LINKS.qq_download.label));
    btnLogin.classList.remove("hidden");
    btnPick.classList.add("hidden");
    btnStop.classList.toggle("hidden", !st.client_running);
    summary.classList.add("hidden");
  }
  renderQQSelectedChips();
}

function renderQQSelectedChips() {
  const box = document.getElementById("qqSelectedChips");
  const users = state.qqConfig?.target_users || [];
  const groups = state.qqConfig?.target_groups || [];
  box.innerHTML = "";
  if (state.qqConfig?.notify_self) {
    const selfChip = document.createElement("span");
    selfChip.className = "target-chip";
    selfChip.textContent = "👤 当前登录本人 QQ";
    box.appendChild(selfChip);
  }
  users.forEach((u, i) => {
    const chip = document.createElement("span");
    chip.className = "target-chip";
    chip.innerHTML = `👤 ${esc(u.name || u.user_id)} <button title="移除">×</button>`;
    chip.querySelector("button").addEventListener("click", async () => {
      state.qqConfig.target_users.splice(i, 1);
      await saveQQConfig();
      renderQQSelectedChips();
      renderQQContactPicker();
    });
    box.appendChild(chip);
  });
  groups.forEach((g, i) => {
    const chip = document.createElement("span");
    chip.className = "target-chip";
    chip.innerHTML = `👥 ${esc(g.name || g.group_id)} <button title="移除">×</button>`;
    chip.querySelector("button").addEventListener("click", async () => {
      state.qqConfig.target_groups.splice(i, 1);
      await saveQQConfig();
      renderQQSelectedChips();
      renderQQContactPicker();
    });
    box.appendChild(chip);
  });
}

function renderQQContactPicker() {
  const box = document.getElementById("qqContactList");
  const kw = document.getElementById("qqContactSearch").value.trim().toLowerCase();
  const friends = (state.qqContacts.friends || []).filter((f) => !kw || `${f.nickname}${f.remark}${f.user_id}`.toLowerCase().includes(kw));
  const groups = (state.qqContacts.groups || []).filter((g) => !kw || `${g.group_name}${g.group_id}`.toLowerCase().includes(kw));
  if (!friends.length && !groups.length) {
    box.innerHTML = `<div class="muted">暂无数据，请点击「刷新好友与群」</div>`;
    return;
  }
  const selUsers = new Set((state.qqConfig?.target_users || []).map((u) => String(u.user_id)));
  const selGroups = new Set((state.qqConfig?.target_groups || []).map((g) => String(g.group_id)));
  box.innerHTML = "";
  for (const f of friends) {
    const label = f.remark ? `${f.remark} (${f.nickname})` : f.nickname;
    const row = document.createElement("label");
    row.className = "contact-row";
    row.innerHTML = `<span><input type="checkbox" ${selUsers.has(String(f.user_id)) ? "checked" : ""}> 👤 ${esc(label)} <span class="muted">(${esc(f.user_id)})</span></span>`;
    row.querySelector("input").addEventListener("change", async (ev) => {
      const list = state.qqConfig.target_users || [];
      if (ev.target.checked) {
        if (!list.some((x) => String(x.user_id) === String(f.user_id))) list.push({ user_id: String(f.user_id), name: label || String(f.user_id) });
      } else {
        state.qqConfig.target_users = list.filter((x) => String(x.user_id) !== String(f.user_id));
      }
      await saveQQConfig();
      renderQQSelectedChips();
    });
    box.appendChild(row);
  }
  for (const g of groups) {
    const row = document.createElement("label");
    row.className = "contact-row";
    row.innerHTML = `<span><input type="checkbox" ${selGroups.has(String(g.group_id)) ? "checked" : ""}> 👥 ${esc(g.group_name)} <span class="muted">(${esc(g.group_id)})</span></span>`;
    row.querySelector("input").addEventListener("change", async (ev) => {
      const list = state.qqConfig.target_groups || [];
      if (ev.target.checked) {
        if (!list.some((x) => String(x.group_id) === String(g.group_id))) list.push({ group_id: String(g.group_id), name: g.group_name });
      } else {
        state.qqConfig.target_groups = list.filter((x) => String(x.group_id) !== String(g.group_id));
      }
      await saveQQConfig();
      renderQQSelectedChips();
    });
    box.appendChild(row);
  }
}

async function saveQQConfig() {
  const payload = {
    qq: {
      mode: document.getElementById("qqMode").value,
      qqnt_path: document.getElementById("qqntPath").value.trim(),
      runtime_dir: document.getElementById("qqRuntimeDir").value.trim(),
      onebot_port: Number(document.getElementById("qqOnebotPort").value) || 3000,
      onebot_token: document.getElementById("qqOnebotToken").value.trim(),
      auto_start_qq: document.getElementById("qqAutoStart").checked,
      notify_self: document.getElementById("qqNotifySelf").checked,
      target_users: state.qqConfig?.target_users || [],
      target_groups: state.qqConfig?.target_groups || [],
    },
    qq_notifier_enabled: document.getElementById("qqNotifierEnabled").checked,
  };
  const res = await api("/api/qq/config", { method: "POST", body: JSON.stringify(payload) });
  state.qqConfig = res.config;
  state.qqStatus = res.status;
  refreshGlobalStatus();
}

async function stepQQQuickLogin(retry = false) {
  try {
    const res = await api("/api/qq/quick-login", {
      method: "POST",
      body: JSON.stringify({ retry: Boolean(retry) }),
    });
    state.qqStatus = res.status;
    renderQQSection(res.status, state.qqConfig);
    const qrBox = document.getElementById("qqQrBox");
    if (res.stage === "qr_ready" && res.qr_image) {
      qrBox.classList.remove("hidden");
      document.getElementById("qqQrImg").src = res.qr_image;
      document.getElementById("qqQrTip").textContent = "请打开手机 QQ「扫一扫」扫描二维码并确认登录（建议使用小号）";
    } else if (res.stage === "online") {
      qrBox.classList.add("hidden");
      toast("QQ 登录成功！");
    } else if (res.stage === "error") {
      toast(res.message, "err");
      if (state.qqTimer) { clearInterval(state.qqTimer); state.qqTimer = null; }
    } else {
      qrBox.classList.remove("hidden");
      document.getElementById("qqQrTip").textContent = res.message || "正在准备二维码...";
    }
  } catch (e) {
    toast(e.message, "err");
  }
}

function renderMoreNotifiers() {
  const box = document.getElementById("moreNotifiersBox");
  const n = state.notifiers;
  box.innerHTML = `
    <div class="card-subpanel">
      <div class="row-gap" style="justify-content:space-between">
        <strong>PushPlus / Server酱 / WxPusher（第三方微信推送）</strong>
        <button class="tiny-link" id="btnOpenPushPlusDoc">获取 PushPlus Token ↗</button>
      </div>
      <div class="form-grid mt-8">
        <label><input type="checkbox" id="mPpEn" ${n.pushplus?.enabled ? "checked" : ""}> 启用 PushPlus
          <input class="input mt-4" id="mPpTok" placeholder="PushPlus Token" value="${esc(n.pushplus?.token || "")}">
        </label>
        <label><input type="checkbox" id="mScEn" ${n.serverchan?.enabled ? "checked" : ""}> 启用 Server酱
          <input class="input mt-4" id="mScKey" placeholder="Server酱 SendKey" value="${esc(n.serverchan?.sendkey || "")}">
        </label>
      </div>
      <div class="form-grid mt-8">
        <label><input type="checkbox" id="mWpEn" ${n.wxpusher?.enabled ? "checked" : ""}> 启用 WxPusher
          <input class="input mt-4" id="mWpTok" placeholder="WxPusher AppToken" value="${esc(n.wxpusher?.app_token || "")}">
        </label>
        <label>WxPusher UID（逗号分隔）
          <input class="input mt-4" id="mWpUids" placeholder="UID_xxxx" value="${esc(n.wxpusher?.uids || "")}">
        </label>
      </div>
    </div>
    <div class="card-subpanel">
      <div class="row-gap" style="justify-content:space-between">
        <strong>钉钉群机器人</strong>
        <div class="row-gap">
          <button class="tiny-link" id="btnOpenDingDoc">查看开通指引 ↗</button>
          <label class="switch-row inline-switch"><input type="checkbox" id="mDingEn" ${n.dingtalk?.enabled ? "checked" : ""}>启用</label>
        </div>
      </div>
      <div class="form-grid mt-8">
        <input class="input" id="mDingUrl" placeholder="Webhook URL" value="${esc(n.dingtalk?.webhook_url || "")}">
        <input class="input" id="mDingSec" placeholder="加签密钥（可选）" value="${esc(n.dingtalk?.secret || "")}">
      </div>
    </div>
    <div class="card-subpanel">
      <div class="row-gap" style="justify-content:space-between">
        <strong>飞书群机器人</strong>
        <div class="row-gap">
          <button class="tiny-link" id="btnOpenFeiDoc">查看开通指引 ↗</button>
          <label class="switch-row inline-switch"><input type="checkbox" id="mFeiEn" ${n.feishu?.enabled ? "checked" : ""}>启用</label>
        </div>
      </div>
      <div class="form-grid mt-8">
        <input class="input" id="mFeiUrl" placeholder="Webhook URL" value="${esc(n.feishu?.webhook_url || "")}">
        <input class="input" id="mFeiSec" placeholder="签名密钥（可选）" value="${esc(n.feishu?.secret || "")}">
      </div>
    </div>
    <div class="card-subpanel">
      <div class="row-gap" style="justify-content:space-between">
        <strong>通用自定义 Webhook</strong>
        <label class="switch-row inline-switch"><input type="checkbox" id="mCustEn" ${n.custom_webhook?.enabled ? "checked" : ""}>启用</label>
      </div>
      <input class="input mt-8" id="mCustUrl" placeholder="推送地址 URL" value="${esc(n.custom_webhook?.url || "")}">
    </div>
  `;
  document.getElementById("btnOpenPushPlusDoc").addEventListener("click", () => openExternalUrl(OFFICIAL_LINKS.pushplus.url, OFFICIAL_LINKS.pushplus.label));
  document.getElementById("btnOpenDingDoc").addEventListener("click", () => openExternalUrl(OFFICIAL_LINKS.dingtalk_bot.url, OFFICIAL_LINKS.dingtalk_bot.label));
  document.getElementById("btnOpenFeiDoc").addEventListener("click", () => openExternalUrl(OFFICIAL_LINKS.feishu_bot.url, OFFICIAL_LINKS.feishu_bot.label));
}

/* ================= 5. 设置（含任务与日志） ================= */
async function loadSettingsPage() {
  const [sData, rData, eData] = await Promise.all([api("/api/settings"), api("/api/routing"), api("/api/engines")]);
  state.routing = rData.routing;
  state.engines = eData.engines || [];

  const s = sData.server || {};
  const u = sData.ui || {};
  document.getElementById("setAutostart").checked = Boolean(sData.autostart);
  document.getElementById("setAutoOpen").checked = u.auto_open_window !== false;
  document.getElementById("setAckTpl").value = s.ack_template || "";

  document.getElementById("advStrictMode").checked = Boolean(state.routing.strict_keyword_mode);
  document.getElementById("advMultiMode").value = state.routing.multi_engine_mode || "parallel";
  document.getElementById("setGwHost").value = s.gateway_host || "127.0.0.1";
  document.getElementById("setGwPort").value = s.gateway_port || 18765;
  document.getElementById("setUiPort").value = s.ui_port || 18766;
  document.getElementById("setApiToken").value = s.api_token || "";
  document.getElementById("setAuthEnabled").checked = s.auth_enabled !== false;
  document.getElementById("advCustomPublicUrl").value = s.public_base_url || "";

  const qwen = state.engines.find((e) => e.id === "qwen");
  document.getElementById("advQwenKey").value = (qwen?.env_vars || {}).OPENAI_API_KEY || "";
  await refreshLogsView();
}

async function refreshLogsView() {
  if (state.activeLogKind === "tasks") {
    document.getElementById("logPanelTasks").classList.remove("hidden");
    document.getElementById("logPanelText").classList.add("hidden");
    const data = await api("/api/tasks?limit=50");
    state.tasks = data.tasks || [];
    renderTasksTimeline();
    if (state.selectedTaskId) await loadTaskDetail(state.selectedTaskId);
    else if (state.tasks.length) await loadTaskDetail(state.tasks[0].id);
  } else {
    document.getElementById("logPanelTasks").classList.add("hidden");
    document.getElementById("logPanelText").classList.remove("hidden");
    const logs = await api("/api/system/logs");
    const viewer = document.getElementById("systemLogViewer");
    if (state.activeLogKind === "detect") viewer.textContent = (logs.detection_logs || []).join("\n") || "暂无检测日志";
    else if (state.activeLogKind === "runtime") viewer.textContent = (logs.runtime_logs || []).join("\n") || "暂无运行日志";
    else viewer.textContent = (logs.qq_logs || []).join("\n") || "暂无 QQ 客户端日志";
  }
}

function renderTasksTimeline() {
  const box = document.getElementById("tasksTimeline");
  if (!state.tasks.length) {
    box.innerHTML = `<div class="muted">暂无处理记录</div>`;
    return;
  }
  box.innerHTML = "";
  for (const t of state.tasks) {
    const div = document.createElement("div");
    div.className = `task-item ${state.selectedTaskId === t.id ? "active" : ""}`;
    const cls = t.status === "succeeded" ? "badge-green" : t.status === "running" ? "badge-primary" : "badge-red";
    div.innerHTML = `
      <div class="row-gap" style="justify-content:space-between">
        <span class="badge ${cls}">${esc(t.status)}</span>
        <span class="muted">${esc(t.source)}</span>
      </div>
      <div class="mt-4"><strong>${esc(t.raw_instruction.slice(0, 44))}</strong></div>
    `;
    div.addEventListener("click", () => loadTaskDetail(t.id));
    box.appendChild(div);
  }
}

async function loadTaskDetail(tid) {
  state.selectedTaskId = tid;
  renderTasksTimeline();
  const data = await api(`/api/tasks/${encodeURIComponent(tid)}`);
  const t = data.task;
  document.getElementById("taskDetailEmpty").classList.add("hidden");
  const body = document.getElementById("taskDetailBody");
  body.classList.remove("hidden");

  const runsHtml = (t.runs || [])
    .map(
      (r) => `
      <div class="card-subpanel mt-8">
        <div class="row-gap" style="justify-content:space-between">
          <strong>${esc(r.engine_name)}</strong>
          <span class="badge ${r.status === "succeeded" ? "badge-green" : "badge-amber"}">${esc(r.status)}</span>
        </div>
        <pre class="terminal-box">${esc(r.stdout_text || r.stderr_text || state.liveLogs[t.id] || "等待输出...")}</pre>
      </div>`
    )
    .join("");

  const notifyHtml = (t.notify_logs || [])
    .map((n) => `<div class="list-row"><span>${esc(n.channel_name)}</span><span class="badge ${n.success ? "badge-green" : "badge-red"}">${n.success ? "已送达" : "失败"} · ${esc(n.detail)}</span></div>`)
    .join("");

  body.innerHTML = `
    <div class="row-gap" style="justify-content:space-between">
      <strong>${esc(t.raw_instruction)}</strong>
      <div class="row-gap">
        ${t.status === "running" ? `<button class="btn btn-ghost btn-sm danger-text" id="btnCancelThis">停止</button>` : ""}
        <button class="btn btn-secondary btn-sm" id="btnRetryThis">重跑一次</button>
      </div>
    </div>
    <div class="sim-reply"><strong>眼镜回执：</strong>${esc(t.ack_text)}</div>
    ${renderAttachmentList(t.id, t.attachments || [])}
    ${runsHtml}
    <div class="mt-12 list-stack">${notifyHtml}</div>
  `;
  const cBtn = document.getElementById("btnCancelThis");
  if (cBtn) cBtn.addEventListener("click", () => api(`/api/tasks/${tid}/cancel`, { method: "POST" }).then(() => toast("已请求停止")));
  document.getElementById("btnRetryThis").addEventListener("click", () => api(`/api/tasks/${tid}/retry`, { method: "POST" }).then(() => { toast("已重新开始"); refreshLogsView(); }));
}

/* ================= SSE 实时流 ================= */
function initEventStream() {
  const es = new EventSource("/api/events");
  const onTaskEvent = () => {
    if (document.getElementById("page-chat").classList.contains("active")) loadChatPage();
    if (document.getElementById("page-settings").classList.contains("active")) refreshLogsView();
  };
  es.addEventListener("task_created", onTaskEvent);
  es.addEventListener("task_updated", onTaskEvent);
  es.addEventListener("task_finished", onTaskEvent);
  es.addEventListener("notify_finished", onTaskEvent);
  es.addEventListener("tasks_cleared", onTaskEvent);

  es.addEventListener("glasses_status_changed", async () => {
    await refreshGlobalStatus();
    if (document.getElementById("page-glasses").classList.contains("active")) renderGlassesHero(state.status);
    if (document.getElementById("page-chat").classList.contains("active")) renderChatGuide(state.status);
  });

  es.addEventListener("glasses_test_passed", async () => {
    try {
      const cur = await api("/api/glasses/connection-test/status");
      renderTestConnState(cur);
    } catch {}
    await refreshGlobalStatus();
    if (document.getElementById("page-glasses").classList.contains("active")) renderGlassesHero(state.status);
    if (document.getElementById("page-chat").classList.contains("active")) loadChatPage();
  });

  es.addEventListener("run_log", (ev) => {
    try {
      const d = JSON.parse(ev.data);
      const line = `[${d.engine_id}] ${d.line}\n`;
      state.liveLogs[d.task_id] = (state.liveLogs[d.task_id] || "") + line;
      const turn = document.querySelector(`.chat-turn[data-tid="${d.task_id}"] .bubble-result`);
      if (turn) {
        turn.textContent = state.liveLogs[d.task_id];
        const msgBox = document.getElementById("chatMessages");
        msgBox.scrollTop = msgBox.scrollHeight;
      }
    } catch {}
  });
}

/* ================= Event Bindings ================= */
document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".nav-item").forEach((btn) =>
    btn.addEventListener("click", () => switchPage(btn.dataset.page))
  );

  document.getElementById("btnQuitApp").addEventListener("click", async () => {
    await api("/api/system/quit", { method: "POST" });
    toast("正在退出...");
  });

  // Page 1: Chat
  document.getElementById("btnChatSend").addEventListener("click", sendChatMessage);
  document.getElementById("chatInput").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && !ev.shiftKey) {
      ev.preventDefault();
      sendChatMessage();
    }
  });
  document.getElementById("btnChatAttach").addEventListener("click", () => {
    document.getElementById("chatFileInput").click();
  });
  document.getElementById("chatFileInput").addEventListener("change", async (ev) => {
    const files = Array.from(ev.target.files || []);
    ev.target.value = "";
    for (const file of files) {
      if (file.size > 25 * 1024 * 1024) {
        toast(`文件 ${file.name} 超过 25 MB 限制`, "err");
        continue;
      }
      try {
        const data_base64 = await readFileAsBase64(file);
        state.pendingFiles.push({
          filename: file.name,
          mime_type: file.type || "application/octet-stream",
          size: file.size,
          data_base64,
        });
      } catch (err) {
        toast(err.message, "err");
      }
    }
    renderPendingChatFiles();
  });
  document.getElementById("btnQuickSendWeixinFile").addEventListener("click", () => {
    document.getElementById("wxDirectFileInput").click();
  });
  document.getElementById("wxDirectFileInput").addEventListener("change", async (ev) => {
    const file = ev.target.files?.[0];
    ev.target.value = "";
    if (file) await sendDirectFileToWeixin(file);
  });
  document.getElementById("btnCloseLightbox").addEventListener("click", window.closeImageLightbox);
  document.getElementById("imageLightboxModal").addEventListener("click", (ev) => {
    if (ev.target.id === "imageLightboxModal") window.closeImageLightbox();
  });
  document.getElementById("btnLightboxSendWx").addEventListener("click", async () => {
    if (state.lightboxCtx) {
      await window.sendAttachmentToWeixin(state.lightboxCtx.taskId, state.lightboxCtx.attId);
    }
  });
  document.getElementById("btnRefreshChat").addEventListener("click", loadChatPage);
  document.getElementById("btnClearChat").addEventListener("click", async () => {
    await api("/api/tasks", { method: "DELETE" });
    toast("已清空对话记录");
    loadChatPage();
  });

  // Page 2: Glasses
  document.getElementById("btnOpenConnectWizard").addEventListener("click", openConnectWizard);
  document.getElementById("btnCloseConnectModal").addEventListener("click", closeConnectWizard);
  document.getElementById("btnTestConnection").addEventListener("click", openTestConnectModal);
  document.getElementById("btnWizGoTestConn").addEventListener("click", () => {
    closeConnectWizard();
    openTestConnectModal();
  });
  document.getElementById("btnCloseTestModal").addEventListener("click", closeTestConnectModal);
  document.getElementById("btnCancelConnTest").addEventListener("click", closeTestConnectModal);
  document.getElementById("btnRetryConnTest").addEventListener("click", startVoiceConnectionTest);
  document.getElementById("btnDoneGoChat").addEventListener("click", async () => {
    await closeTestConnectModal();
    switchPage("chat");
  });
  document.getElementById("btnResetGlasses").addEventListener("click", async () => {
    await api("/api/glasses/disconnect", { method: "POST" });
    await loadGlassesPage();
    toast("已重置眼镜接入状态");
  });

  document.getElementById("btnOpenQwenPlatformTop").addEventListener("click", () =>
    openExternalUrl(OFFICIAL_LINKS.qwen_skill_dev.url, OFFICIAL_LINKS.qwen_skill_dev.label)
  );
  document.getElementById("btnWizOpenDeviceManage").addEventListener("click", () =>
    openExternalUrl(OFFICIAL_LINKS.qwen_device_manage.url, OFFICIAL_LINKS.qwen_device_manage.label)
  );
  document.getElementById("btnWizOpenMcpPlugin").addEventListener("click", () =>
    openExternalUrl(OFFICIAL_LINKS.qwen_mcp_plugin.url, OFFICIAL_LINKS.qwen_mcp_plugin.label)
  );
  document.getElementById("btnWizOpenSkillDev").addEventListener("click", () =>
    openExternalUrl(OFFICIAL_LINKS.qwen_skill_dev.url, OFFICIAL_LINKS.qwen_skill_dev.label)
  );
  document.getElementById("btnWizOpenSkillList").addEventListener("click", () =>
    openExternalUrl(OFFICIAL_LINKS.qwen_skill_list.url, OFFICIAL_LINKS.qwen_skill_list.label)
  );
  document.getElementById("btnWizOpenDeviceLog").addEventListener("click", () =>
    openExternalUrl(OFFICIAL_LINKS.qwen_device_log.url, OFFICIAL_LINKS.qwen_device_log.label)
  );
  document.getElementById("btnWizOpenApiPlugin").addEventListener("click", () =>
    openExternalUrl(OFFICIAL_LINKS.qwen_api_plugin.url, OFFICIAL_LINKS.qwen_api_plugin.label)
  );

  const syncPromptsAction = async () => {
    const wakeInput = document.getElementById("glassesWakeName");
    const aliasInput = document.getElementById("glassesTriggerAliases");
    const wakeName = (wakeInput?.value || state.status?.glasses?.wake_name || "电脑助手").trim();
    const triggerAliases = (aliasInput ? aliasInput.value : (state.status?.glasses?.trigger_aliases ?? "使用电脑,发给电脑")).trim();
    const res = await api("/api/glasses/sync-prompts", {
      method: "POST",
      body: JSON.stringify({ wake_name: wakeName, trigger_aliases: triggerAliases }),
    });
    if (wakeInput) wakeInput.value = res.wake_name || "电脑助手";
    if (aliasInput) aliasInput.value = res.trigger_aliases ?? "";
    const skillPre = document.getElementById("glassesSkillPreview");
    if (skillPre) skillPre.textContent = res.skill_markdown || "";
    window.location.href = res.download_zip_url || "/api/wizard/skill-package.zip";
    refreshGlobalStatus();
    toast(`已更新默认唤醒词「${res.wake_name || "电脑助手"}」并生成最新技能包 qwen-pc-assistant.zip，请在千问平台「上传 Skill」勾选「同标识覆盖」`);
  };
  document.getElementById("btnSyncPromptsTop").addEventListener("click", syncPromptsAction);
  document.getElementById("btnSaveSyncWakePrompt").addEventListener("click", syncPromptsAction);
  document.getElementById("btnCopySkillMd").addEventListener("click", async () => {
    const pre = document.getElementById("glassesSkillPreview");
    if (pre?.textContent) {
      copyText(pre.textContent, "标准 SKILL.md");
    } else {
      const wiz = await api("/api/wizard");
      copyText(wiz.skill_markdown || "", "标准 SKILL.md");
    }
  });
  document.getElementById("btnOpenSkillDevFromCard").addEventListener("click", () =>
    openExternalUrl(OFFICIAL_LINKS.qwen_skill_dev.url, OFFICIAL_LINKS.qwen_skill_dev.label)
  );

  document.getElementById("btnAddPrompt").addEventListener("click", () => openPromptModal(-1));
  document.getElementById("btnClosePromptModal").addEventListener("click", () => document.getElementById("promptModal").classList.add("hidden"));
  document.getElementById("btnCancelPrompt").addEventListener("click", () => document.getElementById("promptModal").classList.add("hidden"));
  document.getElementById("btnBrowsePmDir").addEventListener("click", async () => {
    const r = await api("/api/system/pick-directory", { method: "POST" });
    if (r.path) document.getElementById("pmWorkdir").value = r.path;
  });
  document.getElementById("btnSavePrompt").addEventListener("click", async () => {
    const kw = document.getElementById("pmKeywords").value.trim();
    const promptTpl = document.getElementById("pmPrompt").value.trim() || "{instruction}";
    if (!kw) return toast("请填写触发该规则的关键词", "err");
    const rule = {
      id: state.editingRuleIndex >= 0 ? state.routing.rules[state.editingRuleIndex].id : `rule_${Date.now()}`,
      name: document.getElementById("pmName").value.trim() || kw.split(",")[0],
      enabled: true,
      match_type: document.getElementById("pmMatchType").value,
      keywords: kw,
      strip_keyword: false,
      workdir: document.getElementById("pmWorkdir").value.trim(),
      prompt_template: promptTpl,
      engine_ids: [],
    };
    if (state.editingRuleIndex >= 0) state.routing.rules[state.editingRuleIndex] = rule;
    else state.routing.rules.push(rule);
    await api("/api/routing", { method: "PUT", body: JSON.stringify({ routing: state.routing }) });
    document.getElementById("promptModal").classList.add("hidden");
    renderPromptCards();
    toast("电脑端处理规则已保存，立即对后续口信生效（无需重新上传眼镜技能包）");
  });

  document.getElementById("btnCopyMcpJson").addEventListener("click", () => {
    if (state.wizardData?.mcp_import_json) {
      copyText(JSON.stringify(state.wizardData.mcp_import_json, null, 2), "MCP 导入 JSON");
    }
  });
  document.getElementById("btnCopyMcpSseJson").addEventListener("click", () => {
    if (state.wizardData?.mcp_sse_json) {
      copyText(JSON.stringify(state.wizardData.mcp_sse_json, null, 2), "SSE 版 MCP JSON");
    }
  });

  const copyCurrentEndpointUrl = () => {
    const u = state.status?.effective_public_url || state.wizardData?.base_url || "";
    if (!u) return toast("正在获取公网地址，请稍候", "err");
    copyText(u, "最新服务地址（请在千问 MCP 插件点「编辑」粘贴到「服务地址」后保存并发布）");
  };
  const openMcpPluginPage = () => openExternalUrl(OFFICIAL_LINKS.qwen_mcp_plugin.url, OFFICIAL_LINKS.qwen_mcp_plugin.label);
  const openSkillListPage = () => openExternalUrl(OFFICIAL_LINKS.qwen_skill_list.url, OFFICIAL_LINKS.qwen_skill_list.label);
  const confirmDriftUpdated = async () => {
    const u = state.status?.effective_public_url || state.wizardData?.base_url || "";
    await api("/api/glasses/mark-configured-url", { method: "POST", body: JSON.stringify({ url: u }) });
    const st = await refreshGlobalStatus();
    renderGlassesHero(st);
    const dw = document.getElementById("testDriftWarn");
    if (dw) dw.classList.add("hidden");
    toast("已确认更新！现在可以用千问眼镜测试连接了");
  };
  document.getElementById("btnDriftCopyUrl").addEventListener("click", copyCurrentEndpointUrl);
  document.getElementById("btnDriftOpenMcp").addEventListener("click", openMcpPluginPage);
  document.getElementById("btnDriftOpenSkillList").addEventListener("click", openSkillListPage);
  document.getElementById("btnDriftDone").addEventListener("click", confirmDriftUpdated);
  document.getElementById("btnTestDriftCopyUrl").addEventListener("click", copyCurrentEndpointUrl);
  document.getElementById("btnTestDriftOpenMcp").addEventListener("click", openMcpPluginPage);
  document.getElementById("btnTestDriftOpenSkillList").addEventListener("click", openSkillListPage);
  document.getElementById("btnTestDriftDone").addEventListener("click", confirmDriftUpdated);

  document.getElementById("fixedTunnelMode").addEventListener("change", syncFixedTunnelFields);
  document.getElementById("btnOpenCfZeroTrust").addEventListener("click", () =>
    openExternalUrl(OFFICIAL_LINKS.cf_zero_trust.url, OFFICIAL_LINKS.cf_zero_trust.label)
  );
  document.getElementById("btnSaveFixedTunnel").addEventListener("click", async () => {
    try {
      const mode = document.getElementById("fixedTunnelMode").value;
      const public_base_url = document.getElementById("fixedPublicUrl").value.trim();
      const cloudflare_tunnel_token = document.getElementById("fixedCfToken").value.trim();
      const r = await api("/api/glasses/fixed-tunnel", {
        method: "POST",
        body: JSON.stringify({ mode, public_base_url, cloudflare_tunnel_token }),
      });
      toast(r.message || "已应用连接地址模式");
      setTimeout(async () => {
        const st = await refreshGlobalStatus();
        renderGlassesHero(st);
      }, 1500);
    } catch (e) {
      toast(e.message, "err");
    }
  });

  // Page 3: Computer Tools
  document.getElementById("btnRedetectAll").addEventListener("click", async () => {
    const res = await api("/api/engines/detect", { method: "POST" });
    state.engines = res.engines || [];
    renderToolsGrid();
    refreshGlobalStatus();
    toast("已重新扫描本机已安装的 AI 工具");
  });
  document.getElementById("btnChangeDefaultDir").addEventListener("click", async () => {
    const r = await api("/api/system/pick-directory", { method: "POST" });
    if (!r.path) return;
    const res = await api("/api/routing", { method: "PUT", body: JSON.stringify({ routing: { default_workdir: r.path } }) });
    state.routing = res.routing;
    document.getElementById("defaultWorkdirText").textContent = r.path;
    toast("已更新默认工作文件夹");
  });

  // Page 4: Notifications — 1) 微信官方 Bot + 2) 企业微信 + 3) QQ
  document.getElementById("wxOfficialEnabled").addEventListener("change", async (ev) => {
    await api("/api/notifiers", { method: "PUT", body: JSON.stringify({ notifiers: { weixin_official: { enabled: ev.target.checked } } }) });
    refreshGlobalStatus();
    toast(ev.target.checked ? "已开启微信官方 Bot 通知" : "已暂停微信官方 Bot 通知");
  });
  document.getElementById("btnWxOfficialLogin").addEventListener("click", startWeixinOfficialQr);
  document.getElementById("btnWxOfficialTest").addEventListener("click", async () => {
    const r = await api("/api/weixin/test-send", { method: "POST" });
    toast(r.detail, r.success ? "ok" : "err");
  });
  document.getElementById("btnWxOfficialSendFile").addEventListener("click", () => {
    document.getElementById("wxDirectFileInput").click();
  });
  document.getElementById("btnWxOfficialLogout").addEventListener("click", async () => {
    await api("/api/weixin/logout", { method: "POST" });
    loadNotifyPage();
    toast("已退出微信官方 Bot 绑定");
  });

  const saveWeCom = async (showToast = true) => {
    const enabled = document.getElementById("wecomEnabled").checked;
    const webhook_url = document.getElementById("wecomWebhookUrl").value.trim();
    const res = await api("/api/notifiers", {
      method: "PUT",
      body: JSON.stringify({ notifiers: { wecom: { enabled, webhook_url } } }),
    });
    state.notifiers = res.notifiers;
    refreshGlobalStatus();
    if (showToast) toast("企业微信设置已保存");
  };
  document.getElementById("wecomEnabled").addEventListener("change", () => saveWeCom(true));
  document.getElementById("btnSaveWecom").addEventListener("click", () => saveWeCom(true));
  document.getElementById("btnTestWecom").addEventListener("click", async () => {
    await saveWeCom(false);
    const r = await api("/api/notifiers/wecom/test", { method: "POST" });
    toast(`${r.channel_name}：${r.detail}`, r.success ? "ok" : "err");
  });
  document.getElementById("btnOpenWecomDoc").addEventListener("click", () =>
    openExternalUrl(OFFICIAL_LINKS.wecom.url, OFFICIAL_LINKS.wecom.label)
  );

  document.getElementById("btnQQQuickLogin").addEventListener("click", async () => {
    await stepQQQuickLogin(true);
    if (!state.qqTimer) state.qqTimer = setInterval(() => stepQQQuickLogin(false), 3000);
  });
  document.getElementById("btnStopQQ").addEventListener("click", async () => {
    await api("/api/qq/stop", { method: "POST" });
    loadNotifyPage();
    toast("已停止 QQ 服务");
  });
  document.getElementById("btnOpenQQTargetPicker").addEventListener("click", () => {
    const panel = document.getElementById("qqPickerPanel");
    panel.classList.toggle("hidden");
    if (!panel.classList.contains("hidden") && !state.qqContacts.friends.length) {
      document.getElementById("btnFetchContacts").click();
    }
  });
  document.getElementById("btnFetchContacts").addEventListener("click", async () => {
    const r = await api("/api/qq/contacts");
    if (!r.ok) return toast(r.message, "err");
    state.qqContacts = { friends: r.friends || [], groups: r.groups || [] };
    renderQQContactPicker();
    toast(`已加载 ${state.qqContacts.friends.length} 位好友、${state.qqContacts.groups.length} 个群`);
  });
  document.getElementById("qqContactSearch").addEventListener("input", renderQQContactPicker);
  document.getElementById("qqNotifierEnabled").addEventListener("change", saveQQConfig);
  document.getElementById("qqNotifySelf").addEventListener("change", async () => {
    await saveQQConfig();
    renderQQSelectedChips();
  });
  document.getElementById("btnAddManualQQ").addEventListener("click", async () => {
    const val = document.getElementById("qqManualId").value.trim();
    const tp = document.getElementById("qqManualType").value;
    if (!val) return;
    if (tp === "user") {
      state.qqConfig.target_users = state.qqConfig.target_users || [];
      if (!state.qqConfig.target_users.some((x) => x.user_id === val)) state.qqConfig.target_users.push({ user_id: val, name: `QQ ${val}` });
    } else {
      state.qqConfig.target_groups = state.qqConfig.target_groups || [];
      if (!state.qqConfig.target_groups.some((x) => x.group_id === val)) state.qqConfig.target_groups.push({ group_id: val, name: `群 ${val}` });
    }
    document.getElementById("qqManualId").value = "";
    await saveQQConfig();
    renderQQSelectedChips();
  });
  document.getElementById("btnTestQQSend").addEventListener("click", async () => {
    await saveQQConfig();
    const r = await api("/api/qq/test-send", { method: "POST" });
    toast(r.detail, r.success ? "ok" : "err");
  });
  document.getElementById("btnBrowseQQNT").addEventListener("click", async () => {
    const r = await api("/api/system/pick-file", { method: "POST" });
    if (r.path) document.getElementById("qqntPath").value = r.path;
  });
  document.getElementById("btnBrowseQQDir").addEventListener("click", async () => {
    const r = await api("/api/system/pick-directory", { method: "POST" });
    if (r.path) document.getElementById("qqRuntimeDir").value = r.path;
  });
  document.getElementById("btnQQSaveCfg").addEventListener("click", async () => {
    await saveQQConfig();
    toast("QQ 高级设置已保存");
  });
  document.getElementById("btnOpenNapcatPage").addEventListener("click", () =>
    openExternalUrl(OFFICIAL_LINKS.napcat_releases.url, OFFICIAL_LINKS.napcat_releases.label)
  );

  document.getElementById("toastEnabled").addEventListener("change", async (ev) => {
    await api("/api/notifiers", { method: "PUT", body: JSON.stringify({ notifiers: { windows_toast: { enabled: ev.target.checked } } }) });
    refreshGlobalStatus();
    toast(ev.target.checked ? "已开启桌面提醒" : "已关闭桌面提醒");
  });
  document.getElementById("btnTestToast").addEventListener("click", async () => {
    const r = await api("/api/notifiers/windows_toast/test", { method: "POST" });
    toast(r.detail, r.success ? "ok" : "err");
  });
  document.getElementById("btnSaveGlassesCb").addEventListener("click", async () => {
    await api("/api/notifiers", {
      method: "PUT",
      body: JSON.stringify({
        notifiers: {
          glasses_reserved: {
            enabled: document.getElementById("glassesCbEnabled").checked,
            callback_url: document.getElementById("glassesCbUrl").value.trim(),
          },
        },
      }),
    });
    toast("已保存预留接口配置");
  });
  document.getElementById("btnSaveMoreNotifiers").addEventListener("click", async () => {
    await api("/api/notifiers", {
      method: "PUT",
      body: JSON.stringify({
        notifiers: {
          pushplus: { enabled: document.getElementById("mPpEn").checked, token: document.getElementById("mPpTok").value.trim() },
          serverchan: { enabled: document.getElementById("mScEn").checked, sendkey: document.getElementById("mScKey").value.trim() },
          wxpusher: { enabled: document.getElementById("mWpEn").checked, app_token: document.getElementById("mWpTok").value.trim(), uids: document.getElementById("mWpUids").value.trim() },
          dingtalk: { enabled: document.getElementById("mDingEn").checked, webhook_url: document.getElementById("mDingUrl").value.trim(), secret: document.getElementById("mDingSec").value.trim() },
          feishu: { enabled: document.getElementById("mFeiEn").checked, webhook_url: document.getElementById("mFeiUrl").value.trim(), secret: document.getElementById("mFeiSec").value.trim() },
          custom_webhook: { enabled: document.getElementById("mCustEn").checked, url: document.getElementById("mCustUrl").value.trim() },
        },
      }),
    });
    refreshGlobalStatus();
    toast("已保存更多通知设置");
  });

  // Page 5: Settings
  document.querySelectorAll("[data-settab]").forEach((btn) =>
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-settab]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      document.querySelectorAll(".set-panel").forEach((p) => p.classList.toggle("active", p.id === `settab-${btn.dataset.settab}`));
      if (btn.dataset.settab === "logs") refreshLogsView();
    })
  );
  document.querySelectorAll("[data-logkind]").forEach((btn) =>
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-logkind]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.activeLogKind = btn.dataset.logkind;
      refreshLogsView();
    })
  );
  document.getElementById("btnRefreshLogsPanel").addEventListener("click", refreshLogsView);

  document.getElementById("btnToggleTheme").addEventListener("click", async () => {
    const next = document.body.dataset.theme === "dark" ? "light" : "dark";
    document.body.dataset.theme = next;
    await api("/api/settings", { method: "PUT", body: JSON.stringify({ ui: { theme: next } }) });
  });
  document.getElementById("btnSaveGeneral").addEventListener("click", async () => {
    await api("/api/settings", {
      method: "PUT",
      body: JSON.stringify({
        server: { ack_template: document.getElementById("setAckTpl").value },
        ui: {
          auto_start: document.getElementById("setAutostart").checked,
          auto_open_window: document.getElementById("setAutoOpen").checked,
        },
      }),
    });
    toast("常规设置已保存");
  });
  document.getElementById("btnExportTemplate").addEventListener("click", () => (window.location.href = "/api/settings/export-template"));
  document.getElementById("inputImportConfig").addEventListener("change", async (ev) => {
    const file = ev.target.files[0];
    if (!file) return;
    try {
      const obj = JSON.parse(await file.text());
      await api("/api/settings/import", { method: "POST", body: JSON.stringify(obj) });
      toast("配置导入成功");
      loadSettingsPage();
    } catch (e) {
      toast(`导入失败：${e.message}`, "err");
    }
  });

  document.getElementById("btnSaveAdvRouting").addEventListener("click", async () => {
    await api("/api/routing", {
      method: "PUT",
      body: JSON.stringify({
        routing: {
          strict_keyword_mode: document.getElementById("advStrictMode").checked,
          multi_engine_mode: document.getElementById("advMultiMode").value,
        },
      }),
    });
    toast("策略已保存");
  });
  document.getElementById("btnRotateToken").addEventListener("click", async () => {
    const r = await api("/api/settings/rotate-token", { method: "POST" });
    document.getElementById("setApiToken").value = r.api_token;
    toast("已重置密钥");
  });
  document.getElementById("btnSaveAdvServer").addEventListener("click", async () => {
    await api("/api/settings", {
      method: "PUT",
      body: JSON.stringify({
        server: {
          gateway_host: document.getElementById("setGwHost").value,
          gateway_port: Number(document.getElementById("setGwPort").value) || 18765,
          ui_port: Number(document.getElementById("setUiPort").value) || 18766,
          api_token: document.getElementById("setApiToken").value.trim(),
          auth_enabled: document.getElementById("setAuthEnabled").checked,
          public_base_url: document.getElementById("advCustomPublicUrl").value.trim(),
        },
      }),
    });
    toast("网络设置已保存");
  });
  document.getElementById("btnSaveQwenKey").addEventListener("click", async () => {
    const key = document.getElementById("advQwenKey").value.trim();
    const updated = state.engines.map((e) => (e.id === "qwen" ? { ...e, env_vars: { ...(e.env_vars || {}), OPENAI_API_KEY: key } } : e));
    await api("/api/engines", { method: "PUT", body: JSON.stringify({ engines: updated }) });
    toast("已保存阿里百炼密钥");
  });
  document.getElementById("btnOpenBailianKey").addEventListener("click", () =>
    openExternalUrl(OFFICIAL_LINKS.bailian_key.url, OFFICIAL_LINKS.bailian_key.label)
  );
  document.getElementById("btnBrowseNewCli").addEventListener("click", async () => {
    const r = await api("/api/system/pick-file", { method: "POST" });
    if (r.path) document.getElementById("newCliPath").value = r.path;
  });
  document.getElementById("btnSaveCustom").addEventListener("click", async () => {
    await api("/api/engines/custom", {
      method: "POST",
      body: JSON.stringify({
        name: document.getElementById("newCliName").value.trim(),
        custom_path: document.getElementById("newCliPath").value.trim(),
        command_template: document.getElementById("newCliTpl").value.trim(),
        description: document.getElementById("newCliDesc").value.trim(),
      }),
    });
    toast("已添加自定义工具，可在「控制电脑」页面勾选");
  });

  initEventStream();
  loadChatPage();
});
