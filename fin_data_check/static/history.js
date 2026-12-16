const labels = {new:"新增", open:"未修复", fixed:"已修复", review:"待复核"};
const tones = {new:"fail", open:"warn", fixed:"pass", review:"skipped"};
const when = run => run.created.slice(0,19).replace("T"," ");
const rate = run => +(100 * run.passed / run.total).toFixed(1);
const fmt = n => n.toLocaleString("zh-CN");

export function createHistory({$, state, esc, btn, modal, notify, post, task, invalidate, download, badge}) {
  let runs = null, presets = [], after, before, comparison, status = "all", metric = "bad";
  const attr = id => `data-value="${esc(id)}"`;
  const pair = () => ({before:before?.id, after:after?.id});
  const earlier = () => runs.slice(runs.indexOf(after)+1).filter(r=>r.scope===after.scope);
  const option = (r, selected) => `<option value="${esc(r.id)}" ${r===selected?"selected":""}>${esc(r.name)} · ${esc(when(r).slice(5))}</option>`;

  function confirmSave(preset) {
    const name = preset ? "模板名称" : "批次名称";
    const title = (state.config.template || state.demo) ? state.config.title.replace(/校验报告$/,"") : "校验";
    const initial = preset ? "" : title + " " + new Date().toLocaleString("zh-CN",{hour12:false});
    modal(preset?"保存模板":"保存到历史", `<div class="editor-grid"><label class="wide">${name}
      <input id="archiveName" maxlength="64" value="${esc(initial)}" placeholder="${preset?"例如 贷后月检":"例如 第一期初检"}">
      <small>仅保存在本机当前用户目录。请避免在名称中填写个人信息。</small></label></div>` +
      (preset ? `<p class="archive-info">保存 ${state.config.rules.length} 条规则、字段映射、脱敏设置和报告标题。模板包含自定义 SQL 和筛选条件，请先检查是否含敏感信息。</p>` :
        `<p class="archive-info">将对当前临时副本重新校验并保存统计、规则名称、原因、建议和定位编码。原始数据表和 SQL 不写入历史。</p>
         <label class="preview"><input id="keepLabels" type="checkbox">额外保留异常记录的未脱敏定位字段</label>
         <small>勾选后，借据号、客户号等定位值可能以明文出现在本机历史和整改报告中。</small>`),
      preset?"确认保存":"复核并保存", () => {
        const name = $("archiveName").value.trim();
        if (!name) throw new Error("请填写名称。");
        const body = {name, config:state.config};
        if (!preset) Object.assign(body,{id:state.db.id, labels:$("keepLabels").checked,
          expected:state.report.results.map(r=>[r.status,r.checked_count,r.bad_count,r.skipped_count])});
        task(async()=>{
          const saved = await post(preset?"presets/save":"history/save",body);
          $("dialog").close();
          if (preset) {
            state.dirty=false;
            notify("模板已保存，可在「我的模板」中使用。");
          } else {
            notify("已保存「"+name+"」。");
            await refresh(saved.id);
            location.hash="history";
          }
        });
        return false;
      });
    $("archiveName").select();
  }

  async function showPresets() {
    presets=(await post("presets")).presets;
    modal("我的模板", `<p>模板保存在本机，可用于字段相同的新数据。载入后需手动运行校验。</p>
      <div class="presets">${presets.map(p=>`<div><div><strong>${esc(p.name)}</strong>
        <small>${p.count} 条规则 · ${esc(when(p))}</small></div>
        ${btn("loadPreset","载入","","",attr(p.id))}${btn("removePreset","删除","","plain",attr(p.id))}</div>`).join("") ||
        '<p>还没有自定义模板。请先在「规则配置」中点击「保存模板」。</p>'}</div>`);
  }

  async function loadPreset(id) {
    const {config} = await post("presets/get",{id});
    const changes=[];
    const tables=state.db.tables;
    for (const spec of Object.values(config.mapping||{})) {
      const candidates = Object.keys(tables).filter(t=>Object.values(spec.columns).every(c=>tables[t].includes(c)));
      if (candidates.includes(spec.source)) continue;
      if (candidates.length!==1) throw new Error("无法唯一匹配「"+spec.source+"」，请在模板中心重新确认字段。");
      changes.push(`<li>${esc(spec.source)} → ${esc(candidates[0])}</li>`);
      spec.source=candidates[0];
    }
    modal("载入模板", `<p>将使用「${esc(presets.find(p=>p.id===id).name)}」的 ${config.rules.length} 条规则和脱敏设置替换当前配置。当前数据源为 ${esc(state.db.name)}。</p>
      ${changes.length?`<p class="archive-info">请确认按字段匹配到的新表</p><ul>${changes.join("")}</ul>`:""}
      <p class="archive-info">请检查自定义 SQL 和列名，确认后手动运行校验。</p>`,"确认载入",()=>{
        state.config=config;
        invalidate();
        location.hash="rules";
        notify("模板已载入，请确认规则并运行校验。");
      });
  }

  function remove(id,preset) {
    const entry=(preset?presets:runs).find(r=>r.id===id);
    modal(preset?"删除模板":"删除历史",`<p>确定删除「${esc(entry.name)}」吗？删除后无法恢复，原始数据文件不受影响。</p>`,
      "确认删除",()=>task(async()=>{
        await post(preset?"presets/delete":"history/delete",{id});
        if (preset) await showPresets();
        else await refresh(after?.id);
        notify("已删除。");
      }),"danger");
  }

  async function detail(id) {
    const {run,rules}=await post("history/detail",{id});
    modal("批次详情",`<h2>${esc(run.name)}</h2>
      ${run.kind==="trial"?`<p class="archive-info">贷款试算 · 容差 ${run.tolerance} 分<br>${run.policies.map(esc).join("<br>")}</p>`:""}
      <p class="archive-info">${esc(when(run))} · 已通过 ${run.passed} / ${run.total} 条规则 · ${run.labels?"保留未脱敏定位字段":"仅保留定位编码"}</p>
      <div class="scroll run-detail"><table><thead><tr><th>规则名称</th><th>状态</th><th>已校验</th><th>异常</th><th>跳过</th><th>定位字段</th></tr></thead>
        <tbody>${rules.map(r=>`<tr><td>${esc(r.name)}</td><td>${badge(r.status)}</td><td>${r.checked==null?"未知":fmt(r.checked)+" "+esc(r.unit)}</td>
          <td>${fmt(r.bad)}</td><td>${fmt(r.skipped)}</td><td>${esc(r.keys.join(" + ") || (r.single?"整批":"未识别"))}${r.hidden?"（已脱敏）":""}</td></tr>`).join("")}</tbody></table></div>`,
      null,null,"template-dialog");
  }

  async function compare(filter="all",page=0) {
    comparison=null;
    status=filter;
    if (before) comparison=await post("history/compare",{...pair(),status,page});
  }

  async function refresh(id) {
    runs=[];
    comparison=null;
    runs=(await post("history")).runs;
    after=runs.find(r=>r.id===id)||runs[0];
    before=after && earlier()[0];
    await compare();
  }

  function trend() {
    const sample=[after,...earlier().slice(0,7)].reverse();
    const percent=metric==="rate";
    const values=sample.map(r=>percent?rate(r):r.bad);
    const max=percent?100:Math.max(1,...values);
    const suffix=percent?"%":"";
    const pts=values.map((v,i)=>[values.length===1?260:36+448*i/(values.length-1),115-80*v/max]);
    const lines=pts.map(p=>p.join(",")).join(" ");
    const desc=sample.map((r,i)=>r.name+" "+values[i]+suffix).join("，");
    const sameDay=sample.every(r=>r.created.slice(0,10)===after.created.slice(0,10));
    const tick=r=>sameDay?when(r).slice(11):when(r).slice(5,10).replace("-","/");
    return `<div class="trend-head"><h2>质量趋势</h2><div class="trend-tabs">
      ${["bad","rate"].map((m,i)=>`<button type="button" aria-pressed="${metric===m}" data-action="trend" data-value="${m}">${i?"规则通过率":"异常数"}</button>`).join("")}</div></div>
      <svg viewBox="0 0 520 150" role="img" aria-label="${esc(desc)}">
        <defs><linearGradient id="trendFill" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#39b38b" stop-opacity=".24"/><stop offset="1" stop-color="#39b38b" stop-opacity=".02"/></linearGradient></defs>
        ${[35,75,115].map(y=>`<path d="M18 ${y}H502" stroke="#dce6e4" stroke-dasharray="4 4"/>`).join("")}
        ${pts.length>1?`<polygon points="36,115 ${lines} 484,115" fill="url(#trendFill)"/>
          <polyline points="${lines}" stroke="#098365" stroke-width="2.8" stroke-linejoin="round" fill="none"/>`:""}
        ${pts.map(([x,y],i)=>`<g text-anchor="middle"><title>${esc(sample[i].name)} · ${esc(when(sample[i]))}</title>
          <circle cx="${x}" cy="${y}" r="4.5" stroke="#098365" stroke-width="2.5" fill="white"/>
          <text x="${x}" y="${y-13}" fill="#086c55" font-weight="600">${fmt(values[i])}${suffix}</text>
          <text x="${x}" y="139" fill="#667786" font-size="12">${esc(tick(sample[i]))}</text></g>`).join("")}
      </svg><small>截至所选复核批次，按保存时间展示最近 ${sample.length} 次同规则校验。</small>`;
  }

  function results() {
    if (!before) return `<section class="panel history-empty"><h2>还需要一次相同规则的校验</h2>
      <p>${after.kind==="trial"?"修正实际计划后重新对比并保存。借据参数、试算算法、舍入方式、尾差和容差须保持一致。":"修正数据并重新导入，使用同一模板校验后保存。两个批次的规则、映射字段和定位方式需要一致。"}</p></section>`;
    if (!comparison) return "";
    const {rows,counts,total,page,limit}=comparison;
    const pages=Math.max(1,Math.ceil(total/limit));
    return `<section class="panel changes">
      <div class="trend-head"><h2>整改对比 <small>异常 ${fmt(before.bad)} → ${fmt(after.bad)} · 跳过 ${fmt(before.skipped)} → ${fmt(after.skipped)}</small></h2>
        ${btn("remediation","导出整改报告","sheet","primary")}</div>
      <div class="totals">${Object.entries(labels).map(([code,label])=>`<button type="button" data-action="changeFilter" ${attr(code)}
        class="${tones[code]}" aria-pressed="${status===code}"><span>${label}</span><strong>${fmt(counts[code])}</strong></button>`).join("")}</div>
      <div class="change-note"><small>按规则与定位键匹配，含警告。缺行、跳过或定位不明均待复核，重复键按两次较大异常数计。</small>
        ${btn("changeFilter","查看全部","","plain",attr("all")+(status==="all"?" disabled":""))}</div>
      ${rows.length?`<div class="change-rows">${rows.map(r=>`<div class="change-row">
        <span class="badge ${tones[r.status]}">${labels[r.status]}</span><div><strong>${esc(r.rule)}</strong>
          <small>${esc(r.label||r.ref)} · 异常 ${r.before} → ${r.after}</small></div>
        <div>${esc(r.note)}<small>${esc(r.reason)}</small></div><div>${esc(r.suggestion)}</div></div>`).join("")}</div>`:
        '<p class="no-changes">该分类下暂无异常记录。</p>'}
      <div class="history-pagination"><small>${labels[status]||"全部"} · ${fmt(total)} 组 · 第 ${page+1} / ${pages} 页</small>
      ${btn("prevChanges","上一页","","plain",page?"":"disabled")}${btn("nextChanges","下一页","","plain",page+1<pages?"":"disabled")}</div>
      </section>`;
  }

  function render() {
    $("title").textContent="校验历史";
    $("meta").textContent="仅显示本机手动保存的批次 · 请对比同一业务范围的数据";
    $("actions").innerHTML=btn("refreshHistory","刷新列表","reset")+btn("returnHome","返回校验","right");
    $("foot").textContent="历史记录和模板保存在当前用户目录，退出工作台后仍会保留。";
    if (runs===null) {
      if (!state.busy) task(refresh);
      return;
    }
    const el=$("history");
    if (!runs.length) {
      el.innerHTML=`<section class="panel history-empty"><h2>还没有保存的批次</h2>
        <p>完成一次校验后，在「校验概览」点击「保存到历史」。保存两个批次后即可对比整改结果。</p>${btn("returnHome","前往校验概览","play","primary")}</section>`;
      return;
    }
    el.innerHTML=`<div class="history-top panel"><div class="compare-select">
      <h2>选择对比批次</h2>
      <label>复核批次<select id="afterRun">${runs.map(r=>option(r,after)).join("")}</select></label>
      <label>基准批次<select id="beforeRun" ${before?"":"disabled"}>${earlier().map(r=>option(r,before)).join("")||"<option>暂无更早的可比批次</option>"}</select></label>
      <small>${after.kind==="trial"?"仅列出相同借据参数、算法、口径和容差的早期试算。":"基准仅列出更早保存且规则一致的批次。"}</small></div>
      <div class="trend">${trend()}</div></div>
      ${results()}
      <section class="panel run-list"><h2>全部批次 <small>共 ${runs.length} 次</small></h2>
        ${runs.map(r=>`<div class="run-row"><div><strong>${esc(r.name)}</strong><small>${esc(when(r))} · ${r.kind==="trial"?"贷款试算 · 容差 "+r.tolerance+" 分":r.total+" 条规则"}</small></div>
        <span>通过率 ${rate(r)}%</span><span>异常 ${fmt(r.bad)}</span><span>跳过 ${fmt(r.skipped)}</span>
        <div class="run-links">${btn("runDetail","详情","","plain",attr(r.id))}${btn("removeRun","删除","","plain",attr(r.id))}</div></div>`).join("")}
      </section>`;
    $("afterRun").onchange=e=>task(()=>{
      after=runs.find(r=>r.id===e.target.value);
      before=earlier()[0];
      return compare();
    });
    $("beforeRun").onchange=e=>task(()=>{
      before=runs.find(r=>r.id===e.target.value);
      return compare();
    });
  }

  const actions={
    saveRun:()=>confirmSave(false), savePreset:()=>confirmSave(true),
    presets:()=>task(showPresets), loadPreset:(_,id)=>task(()=>loadPreset(id)),
    removePreset:(_,id)=>remove(id,true), removeRun:(_,id)=>remove(id,false),
    refreshHistory:()=>task(()=>refresh(after?.id)), returnHome:()=>{location.hash="home";},
    trend:(_,key)=>{metric=key;render();},
    changeFilter:(_,key)=>task(()=>compare(status===key?"all":key)),
    nextChanges:()=>task(()=>compare(status,comparison.page+1)),
    prevChanges:()=>task(()=>compare(status,comparison.page-1)),
    runDetail:(_,id)=>task(()=>detail(id)),
    remediation:()=>task(async()=>{
      const data=await post("history/xlsx",pair());
      download(data,"fin-data-check-整改报告.xlsx",data.type);
      notify("已导出全部分类和规则对比，包含负责人、处理备注两列。");
    })
  };
  return {render,actions,refresh};
}
