import { createEditor, RULE_NAMES } from "./editor.js";
import { createHistory } from "./history.js";
import { createTrial } from "./trial.js";

const $ = id => document.getElementById(id);
const statusNames = {pass:"通过", fail:"失败", warn:"警告", error:"执行错误", skipped:"无法复核"};
const paths = {
  template:"M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
  sheet:"M5 2h10l5 5v15H5zM15 2v6h5M8 12h9M8 16h9M12 12v7",
  skipped:"M9 7v10m6-10v10M22 12a10 10 0 11-20 0 10 10 0 0120 0",
  play: "M6 4v16l14-8z", edit:"M14 5l5 5M4 15l12-12a2 2 0 013 0l2 2a2 2 0 010 3L9 20l-6 1z",
  download:"M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5", upload:"M12 16V3M7 8l5-5 5 5M4 15v5h16v-5",
  search:"M17 17l4 4M19 11a8 8 0 11-16 0 8 8 0 0116 0",
  help:"M22 12a10 10 0 11-20 0 10 10 0 0120 0M9 9a3 3 0 016 0c0 2-3 2-3 5m0 3h.01",
  shield:"M12 2l9 4v6q0 6-9 10-9-4-9-10V6zM8 12l3 3 5-6",
  reset:"M3 4v6h6M4 9a9 9 0 11-.4 5", close:"M6 6l12 12M6 18L18 6",
  database:"M3 6a9 3 0 1018 0 9 3 0 10-18 0v12a9 3 0 0018 0V6M3 12a9 3 0 0018 0",
  settings:"M4 7h6m4 0h6M4 17h10m4 0h2M14 7a2 2 0 11-4 0 2 2 0 014 0M18 17a2 2 0 11-4 0 2 2 0 014 0",
  copy:"M8 8h12v13H8zM4 16H3V3h12v1", delete:"M3 6h18M6 6l1 15h10l1-15M9 6V3h6v3M10 10v7m4-7v7",
  plus:"M5 12h14M12 5v14", right:"M9 6l6 6-6 6", clock:"M22 12a10 10 0 11-20 0 10 10 0 0120 0M12 6v6l4 2",
  pass:"M5 12l4 4L19 6", fail:"M6 6l12 12M6 18L18 6", warn:"M12 7v6m0 4h.1M12 2l10 19H2z",
  error:"M12 7v6m0 4h.1M22 12a10 10 0 11-20 0 10 10 0 0120 0"
};
const esc = value => String(value ?? "").replace(/[&<>"']/g, c =>
  ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"})[c]);
const icon = name => `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[name]}"/></svg>`;
document.querySelectorAll("[data-icon]").forEach(el => el.outerHTML = icon(el.dataset.icon));
const btn = (action, text, glyph, cls="", attr="") =>
  `<button type="button" class="btn ${cls}" data-action="${action}" ${attr}>${glyph ? icon(glyph) : ""}${text}</button>`;
const badge = status => `<span class="badge ${status}">${icon(status)}${statusNames[status]}</span>`;
const page = () => ["rules", "source", "history", "trial"].includes(location.hash.slice(1)) ? location.hash.slice(1) : "home";
const types = Object.keys(statusNames);
const state = {
  db:null, demo:false, config:{title:"数据校验报告", mask_columns:[], rules:[]},
  sample:20, report:null, time:"", filter:"all", busy:false, dirty:false
};
const rules = () => state.config.rules;
let saveModal, toastTimer;

function notify(text) {
  clearTimeout(toastTimer);
  $("toast").textContent = text;
  $("toast").hidden = false;
  toastTimer = setTimeout(() => { $("toast").hidden = true; }, 3500);
}
function showError(error) {
  const el = $("dialog").open ? $("validation") : $("message");
  el.textContent = error.message || String(error);
  el.hidden = false;
  if (el === $("message")) el.scrollIntoView({block:"nearest"});
}
async function post(endpoint, body={}) {
  const response = await fetch("/api/"+endpoint, {
    method:"POST", headers:{"Content-Type":"application/json", "X-FDC":"1"}, body:JSON.stringify(body)
  }).catch(() => { throw new Error("连接中断，请确认本机的 fin-data-check 服务仍在运行。"); });
  if (response.ok && endpoint.endsWith("xlsx")) return response.blob();
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "处理失败，请检查输入。");
  return result;
}
async function task(fn) {
  if (state.busy) return;
  state.busy = true;
  $("message").hidden = true;
  document.body.classList.add("busy");
  $("list").inert = true;
  $("history").inert = true;
  $("trial").inert = true;
  try { await fn(); }
  catch (err) { showError(err); }
  finally {
    state.busy = false;
    document.body.classList.remove("busy");
    $("list").inert = false;
    $("history").inert = false;
    $("trial").inert = false;
    render();
  }
}
function download(content, filename, type) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([content], {type}));
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}
function resetFilters() {
  state.filter = "all";
  $("table").value = "";
  $("search").value = "";
}
function invalidate() {
  state.report = null;
  state.dirty = true;
  resetFilters();
  render();
}
async function run() {
  if (!state.db || !rules().length) throw new Error("请先选择数据库并配置规则。");
  state.report = null;
  $("meta").textContent = "正在校验 " + rules().length + " 条规则…";
  const data = await post("check", {id:state.db.id, config:state.config, sample:state.sample});
  state.report = data;
  state.time = new Date().toLocaleTimeString("zh-CN", {hour12:false});
  resetFilters();
}
async function useDemo() {
  const {config, ...db} = await post("demo");
  Object.assign(state, {db, config, demo:true, dirty:false, sample:20});
  await run();
}
function selectFiles(files) {
  if (!files.length || state.busy) return;
  if (files.length>32 || files.reduce((total,f)=>total+f.size,0)>32*1024*1024)
    return showError("一次最多选择 32 个文件，合计不超过 32 MiB。");
  const sheets=files.every(f=>/\.(csv|xlsx)$/i.test(f.name));
  if (!sheets && (files.length>1 || files.some(f=>/\.xls[xmb]?$/i.test(f.name))))
    return showError("请只选 .xlsx、.csv 或单个 SQLite 文件。旧版 .xls 请先另存为 .xlsx。");
  if (sheets && state.demo && !state.dirty) return task(()=>loadDb(files,true));
  modal("切换数据源",
    `<p>将打开 <strong>${esc(files.map(f=>f.name).join("、"))}</strong> 的本机副本，清空当前规则和结果。需要保留配置时，请先导出 YAML。</p>`,
    "确认切换", ()=>task(()=>loadDb(files,sheets)));
}
function encode(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve({name:file.name,data:reader.result.split(",")[1]});
    reader.onerror = () => reject(new Error("无法读取所选文件。"));
    reader.readAsDataURL(file);
  });
}
async function loadDb(files, sheets) {
  $("meta").textContent="正在读取本机文件…";
  const encoded=await Promise.all(files.map(encode));
  const db = sheets ? await post("files",{files:encoded}) : await post("database",encoded[0]);
  Object.assign(state, {db, demo:false, report:null, dirty:false, sample:0,
    config:{title:db.name+" 数据校验报告", rules:[], mask_columns:[]}});
  resetFilters();
  if (sheets) {
    await openTemplates();
  } else {
    location.hash = "rules";
    notify(db.warnings?.length ? "已跳过无法读取的对象，详情见数据源。" : "已打开数据库副本，请添加规则或导入 YAML。当前只统计数量。");
  }
}

function render() {
  const view = page();
  const home = view === "home", editing = view === "rules";
  document.querySelectorAll("nav a").forEach(a => {
    if (a.hash === "#"+view) a.setAttribute("aria-current","page");
    else a.removeAttribute("aria-current");
  });
  $("history").hidden = view!=="history";
  $("trial").hidden = view!=="trial";
  if (view==="trial") {
    for (const id of ["source","overview","list"]) $(id).hidden=true;
    trial.render();
    return;
  }
  if (view==="history") {
    for (const id of ["source","overview","list","demoTag"]) $(id).hidden=true;
    archive.render();
    return;
  }
  $("title").textContent = {home:"数据校验工作台", rules:"规则配置", source:"数据源"}[view];
  $("demoTag").hidden = !state.demo;
  const db = state.db;
  if (db) {
    const recent = state.report ? "上次运行 " + state.time : "等待运行";
    $("meta").innerHTML = `<a href="#source" title="查看数据源">${icon("database")}${esc(db.name)}</a>
      <span>${Object.keys(db.tables).length} 张表</span><span>${icon("clock")}${recent}</span>`;
  } else if (!state.busy) $("meta").textContent = "请重新载入演示库或选择本机数据文件。";
  const settings = btn("settings","校验设置","settings");
  const templates = btn("templates","模板中心","template","",db ? "" : "disabled");
  const runBtn = btn("run", "运行校验", "play", "primary", db && rules().length ? "" : "disabled");
  $("actions").innerHTML = home
    ? btn("upload","导入数据","upload") + templates + settings
      + btn("saveRun","保存到历史","clock","",state.report && !state.report.results.some(r=>r.error) ? "" : "disabled")
      + btn("report","导出报告","download","",state.report ? "" : "disabled")
      + btn("xlsx","导出异常 Excel","sheet","",state.report ? "" : "disabled") + runBtn
    : editing
    ? templates + btn("presets","我的模板","copy") + btn("savePreset","保存模板","template","",rules().length ? "" : "disabled")
      + btn("import","导入 YAML","upload","",db ? "" : "disabled") + btn("export","导出 YAML","download","",rules().length ? "" : "disabled")
      + btn("new","新建规则","plus","primary",rules().length >= 200 || !db ? "disabled" : "")
    : templates + btn("rules","配置规则","right","primary");
  $("foot").textContent = "本机只读校验 · " + (state.sample ? "每条最多展示 "+state.sample+" 条样本" : "仅统计，不展示样本")
    + (state.config.mask_columns.length ? " · 脱敏字段 " + state.config.mask_columns.join("、") : "");
  $("source").hidden = home || editing;
  $("overview").hidden = !home || !state.report;
  $("list").hidden = !(editing || home);
  if (view === "source") {
    $("schema").innerHTML = Object.entries(db?.tables || {}).map(([name,cols]) =>
      `<details open><summary>${esc(name)} <small>${cols.length} 个字段</small></summary>
        <div class="chips">${cols.map(c => `<code>${esc(c)}</code>`).join("")}</div></details>`
    ).join("") || "<p>暂无可用的数据表。</p>";
    for (const warning of db?.warnings || []) {
      const note = document.createElement("p");
      note.className = "problem";
      note.textContent = warning;
      $("schema").append(note);
    }
    return;
  }
  if (home && state.report) renderOverview();
  const table = $("table").value;
  const names = [...new Set(rules().map(r => r.table).filter(Boolean))];
  $("table").innerHTML = '<option value="">全部数据表</option>' +
    names.map(n => `<option>${esc(n)}</option>`).join("");
  if (names.includes(table)) $("table").value = table;
  drawRows();
}

function renderOverview() {
  const rows = state.report.results;
  const counts = Object.fromEntries(types.map(s => [s, rows.filter(r => r.status === s).length]));
  let offset = 0;
  const arcs = types.map(s => {
    const length = 100 * counts[s] / rows.length;
    const gap = length < 100 ? Math.min(0.65, length/4) : 0;
    const arc = `<circle class="${s}" cx="70" cy="70" r="60" pathLength="100"
      stroke-dasharray="${length-gap} 100" stroke-dashoffset="${-offset}"/>`;
    offset += length;
    return arc;
  }).join("");
  const groups = new Map();
  for (const row of rows) {
    const key = row.table || "自定义 SQL";
    if (!groups.has(key)) groups.set(key, {n:0, pass:0,fail:0,warn:0,error:0,skipped:0});
    const group = groups.get(key);
    group.n++; group[row.status]++;
  }
  const max = Math.max(...Array.from(groups.values(), g => g.n));
  const bars = Array.from(groups, ([name,g]) => `<div class="bar-row">
    <code title="${esc(name)}">${esc(name)}</code>
    <div class="bar">${types.map(s => `<i class="${s}" style="width:${g[s]*100/max}%"></i>`).join("")}</div>
    <span>${g.n-g.pass} <small>/ ${g.n}</small></span></div>`).join("");
  const percent = 100*counts.pass/rows.length;
  const rate = Number.isInteger(percent) ? percent : percent.toFixed(1);
  $("overview").innerHTML = `<div class="summary">
    <div class="donut">
      <svg viewBox="0 0 140 140" aria-hidden="true">${arcs}</svg>
      <div><strong>${rate}<small>%</small></strong><span>通过率</span></div>
    </div>
    <div class="summary-info"><h2>校验结果 <small>共 ${rows.length} 条规则</small></h2>
    <div class="metrics">${types.map(s => `<div class="metric ${s}"><i></i>${statusNames[s]}<b>${counts[s]}</b></div>`).join("")}</div>
    </div></div>
    <div class="chart"><h2>各表校验分布<small>未通过 / 总数</small></h2><div class="bars">${bars}</div></div>`;
}

const target = r => [r.table,r.column?.split(".").pop() || r.group_by || r.columns?.join(", ")].filter(Boolean).join(".") || "自定义 SQL";
const issue = (r, result) => {
  if (result.error) return "—";
  if (!result.bad_count) return "0";
  const unit = esc(result.unit);
  return result.bad_count.toLocaleString("zh-CN")+" "+unit;
};
function drawRows() {
  const editing = page()==="rules";
  const results = state.report?.results;
  const table = $("table").value, q = $("search").value.toLowerCase().trim();
  const filterNames = {all:"全部",fail:"失败",pass:"通过",warn:"警告",skipped:"无法复核",error:"执行错误"};
  const list = rules().map((rule,i) => ({rule,i,result:results?.[i]}))
    .filter(({rule:r}) => (!table || table === r.table) &&
      [r.name,r.type,RULE_NAMES[r.type],target(r),r.ref_table,r.ref_column,r.sum_column,r.description]
      .join(" ").toLowerCase().includes(q));
  if (results?.some(r=>r.skipped_count)) filterNames.partial="含跳过";
  const matches = (result,s) => s==="all" || (s==="partial" ? result?.skipped_count>0 : result?.status===s);
  const visible = list.filter(({result}) => editing || !results || matches(result,state.filter));
  $("filters").innerHTML = editing ? `<h2>校验规则 <small>共 ${rules().length} 条</small></h2>`
    : results ? Object.entries(filterNames).map(([s,label]) => {
      const count = list.filter(l => matches(l.result,s)).length;
      return `<button type="button" data-action="filter" data-value="${s}" aria-pressed="${state.filter === s}">${label}<small>${count}</small></button>`;
    }).join("") : "<h2>待校验规则</h2>";
  $("count").innerHTML = editing
    ? `<span>显示 ${visible.length} / ${rules().length} 条 · 可保存模板或导出 YAML 留存。</span>${btn("run","运行校验","play","primary",rules().length ? "" : "disabled")}`
    : `<span>显示 ${visible.length} / ${rules().length} 条规则</span>${btn("rules","配置规则","edit","plain")}`;
  if (!visible.length) {
    const empty = !rules().length;
    $("rows").innerHTML = `<div class="empty"><h2>${empty ? "还没有校验规则" : "没有符合条件的规则"}</h2>
      <p>${empty ? "新建规则或导入已有的 YAML 配置后开始校验。" : "试试更换状态、表名或关键词。"}</p>
      ${!state.db ? btn("demo","载入演示库","reset") : empty ? btn(editing?"new":"rules",editing?"新建规则":"配置规则","plus","primary") : btn("clear","清除筛选","reset")}</div>`;
    return;
  }
  const body = visible.map(({rule:r,i,result}) => {
    const op = (action,title,glyph) => btn(action,"",glyph,"icon",`data-i="${i}" title="${title}" aria-label="${title} ${esc(r.name)}"`);
    const name = `<button class="rule-name" aria-label="${esc(r.name||r.type)}" data-action="${editing||!result?"edit":"detail"}" data-i="${i}">${esc(r.name||r.type)}
      ${result && !editing ? `<small>${esc(result.coverage)}</small>` : ""}</button>`;
    const status = editing ? `<span class="level">${r.severity==="warn"?"警告":"错误"}</span>`
      : result ? badge(result.status) : '<span class="level">待运行</span>';
    const end = editing ? op("edit","编辑","edit")+op("copy","复制","copy")+op("delete","删除","delete")
      : result ? op("detail","查看详情","right") : op("edit","编辑","edit");
    return `<div class="check-row ${editing?"editing":""}" data-index="${i}">
      <div>${status}</div>${name}<span class="kind">${esc(RULE_NAMES[r.type]||r.type)}</span>
      <code class="target">${esc(target(r))}</code>
      ${editing?"":`<span class="number ${result?.status||""}">${result?issue(r,result):"—"}</span>`}
      <div class="ops">${end}</div></div>`;
  }).join("");
  $("rows").innerHTML = `<div class="check-row labels ${editing?"editing":""}">
    <span>${editing?"级别":"状态"}</span><span>规则名称</span><span>规则类型</span><span>校验对象</span>
    ${editing?"":"<span class='number'>问题数</span>"}<span class="ops">${editing?"操作":""}</span></div>` + body;
}

function modal(title, content, saveLabel, onSave, kind="") {
  $("dialog").className = kind;
  $("dialogTitle").textContent = title;
  $("fields").className = kind==="editor" ? "editor-grid" : "";
  $("fields").innerHTML = content;
  $("validation").hidden = true;
  $("modalActions").innerHTML = saveLabel ?
    btn("close","取消") + `<button type="submit" class="btn ${kind==="danger"?"danger":"primary"}">${saveLabel}</button>` :
    btn("close","关闭");
  saveModal = onSave;
  if (!$("dialog").open) $("dialog").showModal();
  $("dialog").querySelector(".modal-body").scrollTop = 0;
}
function edit(index, copy=false) {
  const existing = rules()[index];
  const draft = copy ? {...existing,name:(existing.name||existing.type)+" 副本"} : existing;
  modal(copy?"复制规则":existing?"编辑规则":"新建规则", "", "保存规则", () => {
    const rule = read();
    if (existing && existing.type === rule.type) {
      for (const key of ["audit","unit","reason","skip_reason","suggestion"]) {
        if (key in existing) rule[key] = existing[key];
      }
    }
    if (existing && !copy) rules()[index] = rule;
    else {
      if (rules().length >= 200) throw new Error("工作台最多支持 200 条规则。");
      rules().push(rule);
    }
    invalidate();
    notify("规则已保存，请重新运行校验。");
  }, "editor");
  const mapped = Object.fromEntries(Object.entries(state.config.mapping||{}).map(([k,v])=>[k,Object.keys(v?.columns||{})]));
  const read = createEditor($("fields"),{...state.db.tables,...mapped},draft || null);
  $("fields").querySelector('input[name="name"]')?.focus();
}
function settings() {
  modal("校验设置", `<div class="editor-grid">
    <label class="wide"><span>报告标题</span><input id="reportName" value="${esc(state.config.title)}"></label>
    <label class="wide"><span>每条规则的样本上限</span><input id="sample" type="number" min="0" max="100" value="${state.sample}">
      <small>0 只统计数量。最多保留 100 条，样本不影响异常总数。</small></label>
    <label class="wide"><span>脱敏字段</span><textarea id="masks" rows="2" placeholder="例如 name, phone, id_card">${esc(state.config.mask_columns.join(", "))}</textarea>
      <small>用逗号分隔查询结果列名。别名也要填写，例如对账的 key_value。SQL 文本和错误信息不脱敏。</small></label>
    </div>`,"保存设置", () => {
    const sample = $("sample").valueAsNumber;
    if (!Number.isInteger(sample) || sample<0 || sample>100) throw new Error("请输入 0 到 100 的整数。");
    const title = $("reportName").value.trim();
    if (!title) throw new Error("报告标题不能为空。");
    state.sample = sample;
    state.config.title = title;
    state.config.mask_columns = [...new Set($("masks").value.split(/[,，\n]/).map(s=>s.trim()).filter(Boolean))];
    invalidate();
    notify("设置已保存，请重新运行校验。");
  });
}
function detail(i) {
  const r=rules()[i], result=state.report.results[i];
  const {columns, sample_rows:rows, note, sql, error} = result;
  const value = v => v===null ? "<em>NULL</em>" : v==="" ? "<em>空字符串</em>" : esc(v);
  const samples = (rows, title, total) => rows.length ? `<h3>${title} <small>展示 ${rows.length} / ${total}</small></h3>
    <div class="scroll"><table><thead><tr>${columns.map(c=>`<th>${esc(c)}</th>`).join("")}</tr></thead>
    <tbody>${rows.map(row=>`<tr>${columns.map(c=>`<td>${value(row[c])}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`
    : total && !state.sample ? "<p>当前只统计数量。可在校验设置中启用样本。</p>" : "";
  const table = samples(rows, "问题样本",result.bad_count) + samples(result.skipped_rows,"无法复核样本",result.skipped_count);
  modal("校验详情", `<div class="detail-line">${badge(result.status)}<strong>${esc(r.name||r.type)}</strong></div>
    <div class="attributes"><div>规则类型<b>${esc(RULE_NAMES[r.type])}</b></div><div>校验对象<b>${esc(target(r))}</b></div>
    <div>问题数<b>${issue(r,result)}</b></div><div>耗时<b>${result.duration_ms.toFixed(2)} ms</b></div></div>
    ${r.description?`<p>${esc(r.description)}</p>`:""}${note ? `<p>${esc(note)}</p>` : ""}
    <p><b>${esc(result.coverage)}</b></p>
    ${[["异常原因",result.reason],["无法复核",result.skip_reason],["修复建议",result.suggestion]]
      .filter(([,v])=>v).map(([k,v])=>`<p><b>${k}</b>　${esc(v)}</p>`).join("")}
    ${error ? `<p class="problem">${esc(error)}</p>` : ""}${table}
    ${sql ? `<h3>校验 SQL</h3><pre>${esc(sql)}</pre>` : ""}`, null, null, "detail");
  $("modalActions").insertAdjacentHTML("beforeend",btn("edit","编辑规则","edit","primary",`data-i="${i}"`));
}
async function openTemplates() {
  const {templates}=await post("templates",{id:state.db.id});
  const tables=state.db.tables;
  const score=e=>e.tables.reduce((sum,t)=>{
    const match=e.mapping[t.key];
    return sum+Object.values(match.columns).filter(Boolean).length/(e.tables.length*Object.keys(t.fields).length);
  },0);
  const best=templates.slice().sort((a,b)=>score(b)-score(a))[0];
  let current=templates.find(e=>e.key===state.config.template)||best;
  const choices=templates.map(e=>`<button type="button" data-template="${e.key}">
    <strong>${esc(e.title)}</strong><small>${e.count} 条规则 · ${e.tables.length} 张表</small></button>`).join("");
  modal("模板中心", `<div class="template-choices">${choices}</div>
    <div class="preset-link">${btn("presets","我的模板","copy","plain")}</div>
    <p id="templateHint"></p><div class="match-info"><b>确认字段匹配</b><span id="matchCount"></span></div>
    <div id="mapped"></div>
    <label class="preview"><input type="checkbox" id="preview" ${state.sample ? "checked" : ""}>在网页和 HTML 中展示样本（每类最多 ${state.sample||20} 条）</label>
    <small>${rules().length?"应用后将替换当前规则和脱敏设置。":""}Excel 清单始终导出全部异常和跳过明细。请先检查字段和单位。</small>`,
    "应用并校验",()=>{
      if (state.busy) return false;
      const mapping=readMapping();
      const sample=$("preview").checked ? (state.sample||20) : 0;
      task(async()=>{
        const {config}=await post("template",{id:state.db.id,template:current.key,mapping});
        $("dialog").close();
        Object.assign(state,{config,sample,dirty:true,report:null});
        location.hash="home";
        await run();
        window.scrollTo(0,0);
        notify("已完成"+current.title+"校验，共 "+config.rules.length+" 条规则。");
      });
      return false;
    }, "template-dialog");
  function options(values,selected){
    return '<option value="">请选择</option>'+values.map(v=>`<option value="${esc(v)}" ${v===selected?"selected":""}>${esc(v)}</option>`).join("");
  }
  function readMapping(){
    return Object.fromEntries(current.tables.map(t=>{
      const source=$("source-"+t.key).value;
      const columns=Object.fromEntries(Object.keys(t.fields).map(c=>[c,$(t.key+"-"+c).value]));
      return [t.key,{source,columns}];
    }));
  }
  function counts(){
    const fields=Array.from($("mapped").querySelectorAll(".col-match select"));
    fields.forEach(c=>c.classList.toggle("unmatched",!c.value));
    $("matchCount").textContent=`已匹配 ${fields.filter(c=>c.value).length} / ${fields.length} 个字段`;
    $("validation").hidden=true;
  }
  function draw(){
    $("templateHint").textContent=current.description;
    $("fields").querySelectorAll("[data-template]").forEach(b=>{
      b.setAttribute("aria-pressed",String(b.dataset.template===current.key));
    });
    $("mapped").innerHTML=current.tables.map(t=>`<section>
      <label class="source-match"><span>${esc(t.label)}</span>
        <select id="source-${t.key}">${options(Object.keys(tables),current.mapping[t.key].source)}</select>
      </label><div id="cols-${t.key}"></div></section>`).join("");
    for (const t of current.tables){
      const select=$("source-"+t.key);
      function fields(initial){
        const cols=tables[select.value]||[];
        const matches=initial||t.matches[select.value]||{};
        $("cols-"+t.key).innerHTML=Object.entries(t.fields).map(([key,title])=>`<label class="col-match">
          <span title="${esc(key)}">${esc(title)}</span><select id="${t.key}-${key}" ${select.value?"":"disabled"}>
          ${options(cols,matches[key])}</select></label>`).join("");
      }
      const previous=state.config.template===current.key && state.config.mapping?.[t.key];
      if (previous && Object.hasOwn(tables,previous.source)) select.value=previous.source;
      fields(previous?.columns);
      select.onchange=()=>fields();
    }
    counts();
  }
  $("mapped").onchange=counts;
  $("fields").querySelectorAll("[data-template]").forEach(b=>b.onclick=()=>{
    current=templates.find(e=>e.key===b.dataset.template);
    draw();
  });
  draw();
}
function help() {
  modal("使用帮助", `<article><h3>1. 导入数据</h3><p>默认显示虚构演示库。点击「导入数据」，可多选 Excel、CSV，或单独打开 SQLite。本机只读取临时副本。MySQL 请使用命令行。</p>
    <h3>2. 选择业务模板</h3><p>在模板中心选择还款计划、流水余额对账或客户资料。确认表名、字段和单位后点击「应用并校验」。也可在「规则配置」新建规则或导入可信 YAML。导入只读取规则与字段映射。刷新会重置工作台，请先保存模板或导出 YAML。</p>
    <h3>3. 查看结果</h3><p>点击规则行查看原因和修复建议。无法复核表示缺少前置数据或没有适用记录。发现异常时优先显示失败或警告，并保留跳过数量。执行错误表示校验未完成。</p>
    <h3>4. 导出结果</h3><p>HTML 报告只保留设置中指定的样本。导出异常 Excel 会对临时副本重新执行所有规则，包含全部异常和跳过明细，忽略样本上限和页面筛选。分享前请检查脱敏设置。</p>
    <h3>5. 跟踪整改</h3><p>在规则配置中保存模板。初检后点击「保存到历史」，修正原文件并重新导入，沿用相同规则再保存一次。在「校验历史」选择同一业务的两个批次，对比异常并导出整改报告。只有再次明确通过的记录才算已修复。</p>
    <h3>6. 贷款试算</h3><p>单笔模式输入元和年利率百分数，或批量导入借据和实际计划。文件统一用分和基点。核对计息、定期供算法、舍入和尾差后再对比。网页只列差异，Excel 含完整预期计划。出现差异时请先复核合同口径。</p></article>`);
}
const archive = createHistory({$, state, esc, btn, modal, notify, post, task, invalidate, download, badge});
const trial = createTrial({$, state, esc, btn, modal, notify, post, task, download, encode, archive});
const actions = {
  ...archive.actions,
  ...trial.actions,
  templates:()=>task(openTemplates),
  xlsx:()=>task(async()=>{
    const data=await post("xlsx",{id:state.db.id,config:state.config});
    download(data,"fin-data-check-异常清单.xlsx",data.type);
    notify("已导出校验概览、全部异常和无法复核明细。");
  }),
  close:()=> $("dialog").close(), settings, help,
  filter:(_,value)=>{state.filter=value; drawRows();},
  rules:()=>{location.hash="rules";},
  clear:()=>{resetFilters();drawRows();},
  new:()=>edit(), edit:i=>edit(i), copy:i=>edit(i,true), detail,
  delete:i=>modal("删除规则",`<p>确定移除「${esc(rules()[i].name || rules()[i].type)}」吗？这只会修改当前页面的配置。</p>`,
    "删除",()=>{rules().splice(i,1);invalidate();},"danger"),
  upload:()=>$("dbFile").click(),
  import:()=>$("yamlFile").click(),
  demo:()=>{
    const reload = ()=>task(async()=>{await useDemo();location.hash="home";});
    if (state.db && (state.dirty || !state.demo)) {
      modal("载入演示库","<p>当前数据库和规则将被替换。需要保留配置时，请先导出 YAML。</p>","确认载入",reload);
    } else reload();
  },
  run:()=>task(async()=>{
    await run(); location.hash="home"; window.scrollTo(0,0);
    notify("校验完成，共 "+rules().length+" 条规则。");
  }),
  export:()=>task(async()=>{
    const {yaml}=await post("export",{name:state.db.name,files:state.db.files,config:state.config});
    download(yaml,"checks.yaml","application/yaml;charset=utf-8");
    state.dirty=false;
  }),
  report:()=>download(state.report.html, "fin-data-check-report.html", "text/html;charset=utf-8")
};
$("form").noValidate = true;
$("form").addEventListener("submit", e=>{
  e.preventDefault();
  try { if (saveModal?.()!==false) $("dialog").close(); }
  catch (err) { showError(err); }
});
document.addEventListener("click",e=>{
  if (state.busy) return;
  const button=e.target.closest("[data-action]");
  if (button) {
    const {action,i,value}=button.dataset;
    actions[action](Number(i),value);
    return;
  }
  const row=e.target.closest("[data-index]");
  if (row && !window.getSelection().toString()) {
    const i=Number(row.dataset.index);
    if (page()==="rules" || !state.report) edit(i); else detail(i);
  }
});
$("search").addEventListener("input",drawRows);
$("table").addEventListener("change",drawRows);
$("dbFile").onchange = e=>{
  const files=Array.from(e.target.files); e.target.value="";
  selectFiles(files);
};
$("yamlFile").onchange = e=>{
  const file=e.target.files[0]; e.target.value="";
  if (!file) return;
  task(async()=>{
    if (file.size>1024*1024) throw new Error("请导入小于 1 MiB 的 YAML 文件。");
    const {config}=await post("parse",{yaml:await file.text()});
    modal("导入规则", `<p>将用 ${config.rules.length} 条规则和新的脱敏设置替换本页配置。当前数据库仍为 <strong>${esc(state.db.name)}</strong>。</p>
      <p>请只导入可信配置。导入后点击「运行校验」才会执行查询。</p>`, "确认导入", ()=>{
      state.config=config;
      invalidate();
      notify("已导入 "+config.rules.length+" 条规则。");
    });
  });
};
const drop = $("drop");
drop.ondragover = e=>{ e.preventDefault(); drop.classList.add("drag"); };
drop.ondragleave = ()=>drop.classList.remove("drag");
drop.ondrop = e=>{
  e.preventDefault();
  drop.classList.remove("drag");
  selectFiles(Array.from(e.dataTransfer.files));
};
window.addEventListener("hashchange",()=>{
  $("dialog").close();
  resetFilters(); render(); window.scrollTo(0,0);
});
task(useDemo);
