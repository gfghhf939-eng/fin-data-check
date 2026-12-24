const options = {
  method:{"等额本息":"等额本息","等额本金":"等额本金"},
  basis:{monthly:"按月",360:"按日 / 360",365:"按日 / 365"},
  annuity:{discount:"按实际天数折现",monthly:"按月公式定期供"},
  rounding:{half_up:"四舍五入",half_even:"四舍六入五成双",floor:"舍去不足一分"},
  tail:{last:"末期结清",recast:"逐期重算分摊"},
  tolerance:{"0":"0 分","1":"1 分"},
  amount_unit:{fen:"分",yuan:"元"},rate_unit:{bp:"基点",percent:"百分数"}
};
const defaults = () => ({loan_id:"",amount:"",rate:"",term:"",method:"等额本息",start:"",due_day:"",
  basis:"monthly",annuity:"discount",rounding:"half_up",tail:"last",tolerance:"0",hide:true,
  amount_unit:"fen",rate_unit:"bp"});
const fmt = n=>n.toLocaleString("zh-CN");
export function createTrial({$,state,esc,btn,modal,notify,post,task,download,encode,archive}) {
  let data=defaults(), source=null, mode="single", demo=false, visited=false;
  let result=null, request=null, filter="", focused=null;
  const batch=()=>mode==="batch";
  const mapped=k=>batch() && source?.schema.mapping.loan.columns[k];
  const attr=k=>`data-value="${esc(k)}"`;

  function body() {
    const {loan_id,amount,rate,term,method,start,due_day,basis,annuity,rounding,tail,tolerance,hide}=data;
    const payload={mode,settings:{start,due_day,basis,annuity,rounding,tail},tolerance:Number(tolerance),hide};
    if (source) Object.assign(payload,{id:source.id,mapping:source.schema.mapping,
      amount_unit:data.amount_unit,rate_unit:data.rate_unit});
    if (!batch()) payload.loan={loan_id,amount,rate,term,method};
    return payload;
  }
  async function run(kind="",page=0,focus=null,analysisPage=0) {
    const input=body();
    const response=await post("trial",{...input,kind,page,loan_index:focus?.index,analysis_page:analysisPage});
    result=response; request=input; filter=kind; focused=focus;
  }
  function clear() {
    result=null; request=null; filter=""; focused=null;
    $("message").hidden=true;
  }
  async function sample() {
    const db=await post("trial/demo");
    clear(); source=db; demo=true; mode="batch"; data={...defaults(),hide:false};
    await run();
  }
  function select(values,selected) {
    return Object.entries(values).map(([v,t])=>
      `<option value="${esc(v)}" ${String(selected)===v?"selected":""}>${esc(t)}</option>`).join("");
  }
  function field(k,title,wide=false,placeholder="",disabled=false) {
    const col=mapped(k);
    const control=col?`<span class="from-col" title="数据来自表内的 ${esc(col)} 列">表内 · ${esc(col)}</span>`:
      options[k]?`<select name="${k}" ${disabled?"disabled":""}>${select(options[k],data[k])}</select>`:
        `<input name="${k}" type="${k==="start"?"date":"text"}" ${!["loan_id","start"].includes(k)?'inputmode="decimal"':""}
          value="${esc(data[k])}" placeholder="${esc(placeholder)}">`;
    return `<label class="${wide?"wide":""}">${title}${control}</label>`;
  }
  function sourceBox() {
    return `<div class="trial-source">
      ${source?`<div><strong>${esc(source.name)}</strong>
        <div>${btn("trialMap","核对字段","settings","plain")}${btn("trialRemove","移除","","plain")}</div></div>`:""}
      <div class="file-controls">
      ${btn("trialPick",source?"更换文件":batch()?"导入借据和实际计划":"导入实际计划","upload")}
      ${state.db?.files?btn("trialCurrent","用当前表格","","plain"):""}</div>
      <small>Excel / CSV · ${source?"金额用"+options.amount_unit[data.amount_unit]+
        (batch()?"，年利率用"+options.rate_unit[data.rate_unit]:""):"导入后可选择文件单位"}。
        ${batch()?"选中的表内口径优先。":"仅对比同一借据号，未导入时只生成预期计划。"}</small></div>`;
  }

  function form() {
    const inactive=!mapped("basis") && data.basis==="monthly" || !batch() && data.method==="等额本金";
    return `<section class="panel trial-setup">
      <div class="trial-tabs">${["single","batch"].map((k,i)=>`<button type="button" data-action="trialMode" ${attr(k)}
        aria-pressed="${mode===k}">${i?"批量导入":"单笔输入"}</button>`).join("")}</div>
      ${batch()?sourceBox():`<div class="trial-grid">
        ${field("loan_id","借据号",false,"如 0002")}${field("method","还款方式")}
        ${field("amount","放款本金（元）",false,"300.00")}${field("rate","年利率（%）",false,"12.00")}
        ${field("term","总期数（月）",false,"1 至 600")}${field("start","放款日")}</div>`}
      <div class="trial-line"><h2>试算口径</h2>${btn("trialHelp","计算说明","help","plain")}</div>
      <div class="trial-grid">
        ${batch()?field("start","放款日"):""}${field("due_day","约定还款日",false,"默认放款日同日")}
        ${field("basis","计息方式")}${field("annuity","按日等额本息算法",!batch(), "",inactive)}
        ${field("rounding","舍入方式")}${field("tail","尾差处理")}${field("tolerance","金额容差")}
        <label class="hide-id"><input type="checkbox" name="hide" ${data.hide?"checked":""}>隐藏借据号</label>
      </div>
      ${batch()?"":sourceBox()}
      ${btn("trialRun",source||batch()?"试算并对比":"生成预期计划","play","primary",batch()&&!source?"disabled":"")}
      </section>`;
  }

  function analysis(info) {
    if (!info.total) return "";
    const page=info.page, pages=Math.ceil(info.total/info.limit);
    const matched=(info.counts.exact||0)+(info.counts.tolerant||0)+(info.counts.ambiguous||0);
    const finding=f=>{
      const alt=f.alternatives.map(v=>`<div class="reason-alt">${esc(v)}</div>`).join("");
      const residual=f.remaining===null?"":f.remaining===0?
        `${f.periods} 期的日期和金额全部吻合`:`仍有 ${fmt(f.remaining)} 项非零金额差，在容差内`;
      return `<article class="reason-card ${f.status}">
        <div class="reason-heading"><b>${esc(f.loan_id)}</b><span class="reason-label">${esc(f.label)}</span>
          <strong>${esc(f.title)}</strong>
          ${btn("trialFocus",`查看 ${fmt(f.differences)} 项`,"","plain",attr(f.index))}</div>
        ${alt}<p>${esc(f.evidence)}</p>
        <small>${residual?esc(residual)+(f.status==="ambiguous"?"。"+esc(f.suggestion):"。"):esc(f.suggestion)}</small>
      </article>`;
    };
    return `<section class="panel reasons" aria-label="差异原因分析">
      <div class="trial-line"><h2>差异原因分析</h2>${btn("trialHow","分析依据","help","plain")}</div>
      <p class="reason-caption">${fmt(info.total)} 组差异中，${fmt(matched)} 组找到候选口径。请核对合同，原始差异保持不变。</p>
      ${info.items.map(finding).join("")}
      ${pages>1?`<div class="trial-pages"><small>第 ${page+1} / ${pages} 页</small>
        ${btn("trialReasonsPrev","上一组","","plain",page?"":"disabled")}
        ${btn("trialReasonsNext","下一组","","plain",page+1<pages?"":"disabled")}</div>`:""}
    </section>`;
  }

  function outputs() {
    $("actions").innerHTML=btn("trialSample","载入示例","reset")+
      btn("trialSave","保存到历史","clock","",result?.compared?"":"disabled")+
      btn("trialExport","导出 Excel","sheet","primary",result?"":"disabled");
    const area=$("trialOutput");
    if (!result || !result.compared) {
      area.innerHTML=`<section class="panel trial-empty"><h2>${result?"已生成 "+fmt(result.periods)+" 期预期计划":"等待试算"}</h2>
        <p>${result?"点击「导出 Excel」查看完整计划。导入实际计划后，可直接在这里查看差异。":
        "填写借据参数，或导入借据表与实际还款计划。预期值独立计算，只在这里列出需要复核的差异。"}</p>
        ${result?btn("trialPick","导入实际计划","upload"):btn("trialSample","体验 3 笔虚构借据","play")}</section>`;
      return;
    }
    const r=result, pages=Math.max(1,Math.ceil(r.total/r.limit));
    const stats=[["借据数",r.loans],["已对齐 / 预期期数",fmt(r.matched)+" / "+fmt(r.periods)],["差异项",r.differences],["容差内非零项",r.within]];
    const row=d=>{
      const tone=d.kind==="金额差异"?"fail":d.kind==="日期差异"?"warn":"skipped";
      const delta=d.delta==null?"—":(d.delta>0?"+":"")+fmt(d.delta);
      const cell=v=>typeof v==="number"?fmt(v):esc(v);
      return `<tr><td>${esc(d.loan_id)}</td><td>${esc(d.period)}</td><td><span class="badge ${tone}">${esc(d.kind)}</span></td>
        <td>${esc(d.field)}</td><td>${cell(d.expected)}</td><td>${cell(d.actual)}</td>
        <td class="${d.delta!=null?"delta":""}">${delta}</td><td>${esc(d.note)}</td></tr>`;
    };
    area.innerHTML=`<section class="panel trial-summary">
      <div class="trial-stats">${stats.map(([label,n])=>`<div><small>${label}</small><b>${fmt(n)}</b></div>`).join("")}</div>
      <div class="trial-policies">${Object.entries(r.policies).map(([k,n])=>`<div>${esc(k)}<span>${n} 笔</span></div>`).join("")}</div>
      ${r.ignored?`<p class="trial-caution">已排除其他借据的 ${fmt(r.ignored)} 行，只对比所填借据号。</p>`:""}</section>
      ${analysis(r.analysis)}
      <section class="panel trial-results" id="trialDifferences" tabindex="-1">
        <div class="trial-line"><h2>逐期差异 <small>金额单位为分</small></h2>
        <select id="trialKind" aria-label="筛选差异类型">${select({"":"全部差异",...Object.fromEntries(Object.entries(r.counts).map(([k,n])=>[k,k+" ("+n+")"]))},filter)}</select></div>
        ${focused?`<div class="trial-focus"><b>${esc(focused.loan_id)}</b>${btn("trialAll","显示全部借据","","plain")}</div>`:""}
        <div class="trial-note">差额 = 实际 − 预期。金额容差 ${r.tolerance} 分，日期和结构单独比较。请先核对合同口径。</div>
        ${r.rows.length?`<div class="trial-scroll"><table><thead><tr>${["借据号","期次","类型","字段","预期","实际","差额","复核提示"].map(h=>`<th>${h}</th>`).join("")}</tr></thead>
        <tbody>${r.rows.map(row).join("")}</tbody></table></div>`:`<div class="trial-ok">${r.differences?"此筛选下没有差异。":"本次所选口径下未发现超出容差的差异。"}</div>`}
        <div class="trial-pages"><small>共 ${fmt(r.total)} 项 · 第 ${r.page+1} / ${pages} 页</small>
          ${btn("trialPrev","上一页","","plain",r.page?"":"disabled")}${btn("trialNext","下一页","","plain",r.page+1<pages?"":"disabled")}</div>
      </section>`;
    $("trialKind").onchange=e=>task(()=>run(e.target.value,0,focused,r.analysis.page));
  }

  function render() {
    $("title").textContent="贷款试算";
    $("demoTag").hidden=!demo;
    $("meta").textContent="逐期核对实际计划，按整笔借据验证可能的差异原因。";
    $("foot").textContent="仅用于测试复核 · 试算差异不代表系统错误 · 完整预期计划及逐笔口径见 Excel";
    if (!visited && !state.busy) {
      visited=true;
      if (!state.db?.files) return task(sample);
      mode="batch";
    }
    $("trial").innerHTML=form()+'<div id="trialOutput"></div>';
    outputs();
    const update=e=>{
      const input=e.target;
      if (!input.name) return;
      data[input.name]=input.type==="checkbox"?input.checked:input.value;
      clear(); outputs();
      if (["basis","method"].includes(input.name)) {
        const algorithm=$("trial").querySelector('[name="annuity"]');
        if (algorithm) algorithm.disabled=!mapped("basis")&&data.basis==="monthly" || !batch()&&data.method==="等额本金";
      }
    };
    $("trial").oninput=update;
    $("trial").onchange=update;
  }

  function mapping() {
    const {schema,tables}=source;
    const specs=schema.tables.filter(t=>batch()||t.key==="repay_plan");
    const list=arr=>Object.fromEntries(arr.map(v=>[v,v]));
    const optionsFor=(arr,value,placeholder)=>select({"":placeholder,...list(arr)},value);
    modal("核对试算字段",`<div class="trial-grid trial-units">
      <label>文件金额单位<select id="trialAmountUnit">${select(options.amount_unit,data.amount_unit)}</select></label>
      ${batch()?`<label>文件年利率单位<select id="trialRateUnit">${select(options.rate_unit,data.rate_unit)}</select></label>`:""}
      </div><p id="trialUnitNote"></p><p>「可选」列留空时使用页面设置。已匹配的列优先。</p>
      <div id="mapped">${specs.map(t=>`<section>
        <label class="source-match">${esc(t.label)}<select id="trial-${t.key}">${optionsFor(Object.keys(tables),schema.mapping[t.key].source,"请选择数据表")}</select></label>
        <div id="trial-cols-${t.key}"></div></section>`).join("")}</div>`,"确认字段",()=>{
      const next={...schema.mapping};
      for(const t of specs) {
        const src=$("trial-"+t.key).value, columns={};
        if (!src) throw new Error("请为"+t.label+"选择数据表。");
        for (const [k,label] of Object.entries(t.fields)) {
          const v=$("trial-"+t.key+"-"+k).value;
          if (!v && !schema.optional.includes(k)) throw new Error("请匹配"+label+"。");
          if (v && Object.values(columns).includes(v)) throw new Error("同一张表内不能重复匹配字段。");
          if (v) columns[k]=v;
        }
        next[t.key]={source:src,columns};
      }
      if (batch() && next.loan.source===next.repay_plan.source) throw new Error("请选择两张不同的数据表。");
      data.amount_unit=$("trialAmountUnit").value;
      if (batch()) data.rate_unit=$("trialRateUnit").value;
      schema.mapping=next;
      clear(); render();
    },"template-dialog");
    function units() {
      const yuan=$("trialAmountUnit").value==="yuan", percent=$("trialRateUnit")?.value==="percent";
      $("trialUnitNote").textContent=(yuan?"12.34 元换算为 1234 分":"金额用整数分")+
        (batch()?(percent?"，12 或 12% 换算为 1200 基点":"，12% 请填 1200 基点"):"")+"。所有金额列使用同一单位。";
    }
    $("trialAmountUnit").onchange=units;
    if (batch()) $("trialRateUnit").onchange=units;
    units();
    for (const t of specs) {
      const src=$("trial-"+t.key);
      function draw(initial) {
        const current=initial?schema.mapping[t.key].columns:t.matches[src.value]||{};
        $("trial-cols-"+t.key).innerHTML=Object.entries(t.fields).map(([k,label])=>{
          const opt=schema.optional.includes(k);
          return `<label>${esc(label.replace(/（分）|（基点）/g,""))}${opt?"（可选）":""}<select id="trial-${t.key}-${k}">
            ${optionsFor(tables[src.value]||[],current[k],opt?"使用页面设置":"请选择")}</select></label>`;
        }).join("");
      }
      src.onchange=()=>draw(false);
      draw(true);
    }
  }

  function save() {
    modal("保存试算对比",`<div class="editor-grid"><label class="wide">批次名称<input maxlength="64" id="trialName" value="贷款试算 ${esc(new Date().toLocaleString("zh-CN",{hour12:false}))}"></label></div>
      <p class="archive-info">仅保存本机统计、试算口径和定位编码。仅在借据参数、试算口径和容差相同的批次间比较。请勿在名称里填写个人信息。</p>
      ${data.hide?"":'<label class="preview"><input type="checkbox" id="trialLabels">额外保存异常的明文借据号和期次</label>'}`,"确认保存",()=>{
      const name=$("trialName").value.trim();
      if (!name) throw new Error("请填写批次名称。");
      task(async()=>{
        const expected={...result};
        for(const k of ["rows","total","page","limit","analysis","sources","units"]) delete expected[k];
        const saved=await post("trial/save",{...request,name,expected,labels:!!$("trialLabels")?.checked});
        $("dialog").close();
        await archive.refresh(saved.id);
        location.hash="history";
        notify("本次试算差异已保存。");
      });
      return false;
    });
    $("trialName").select();
  }

  function useFile(db) {
    if (demo) data=defaults();
    data.amount_unit="fen"; data.rate_unit="bp";
    data.hide=true;
    demo=false; source=db; clear();
    mapping();
  }
  $("trialFiles").onchange=e=>{
    const files=Array.from(e.target.files);
    e.target.value="";
    if (!files.length) return;
    task(async()=>{
      if (files.length>32 || files.reduce((a,f)=>a+f.size,0)>32*1024*1024) throw new Error("请选择不超过 32 个文件，合计不超过 32 MiB。");
      useFile(await post("trial/files",{files:await Promise.all(files.map(encode))}));
    });
  };
  const actions={
    trialMode:(_,v)=>{
      if (mode===v) return;
      if (demo) { demo=false;source=null;data=defaults(); }
      mode=v;clear();render();
    },
    trialSample:()=>task(sample), trialPick:()=>$("trialFiles").click(),
    trialCurrent:()=>task(async()=>{
      const schema=await post("trial/fields",{id:state.db.id});
      useFile({...state.db,schema});
    }),
    trialMap:mapping,trialRemove:()=>{source=null;demo=false;clear();data.hide=true;render();},
    trialHelp:()=>modal("试算口径说明",`<article><h3>日期与利息</h3><p>放款次月首还，短月取月末，次月恢复约定日。按月用年利率除以 12，按日用年利率乘实际天数再除以固定 360 或 365，含起日不含止日。</p>
      <h3>按日等额本息</h3><p>折现法按实际天数求等额期供。月公式法按年利率除以 12 确定期供。两者均按实际天数算利息，可能产生不同本金和尾差。</p>
      <h3>舍入与尾差</h3><p>每期利息和定额分别舍入到分。末期结清保持前期定额，逐期重算按剩余本金和剩余期限重算定额。最后一期均结清余额。</p>
      <h3>比较范围</h3><p>按借据号和期次唯一对齐。缺期、多期和重复期只报告结构差异。仅用于固定利率常规还款，未考虑提前还款、逾期及节假日调整。</p></article>`),
    trialRun:()=>task(async()=>{clear();await run();}),
    trialHow:()=>modal("如何理解原因分析",`<article>
      <h3>先核对记录</h3><p>只分析有差异的借据。缺期、重复、格式异常等情况先修正数据。借据号无法匹配的记录单独列出。</p>
      <h3>逐笔尝试其他口径</h3><p>保留本金、利率、还款方式、期限和放款日，尝试不同计息方式、期供算法、舍入和尾差。只有日期能唯一对应另一个固定还款日时才尝试改日。</p>
      <h3>保留所有并列结果</h3><p>各期还款日须相同，四个金额字段均需在容差内。优先非零差额最少、修改项最少的组合。即使逐项吻合，也请按合同复核。分析不会修改结果、历史或源文件。</p></article>`),
    trialFocus:(_,v)=>task(async()=>{
      const target=result.analysis.items.find(f=>f.index===Number(v));
      await run("",0,target,result.analysis.page);
      requestAnimationFrame(()=>$("trialDifferences")?.focus());
    }),
    trialAll:()=>task(()=>run("",0,null,result.analysis.page)),
    trialReasonsPrev:()=>task(()=>run("",0,null,result.analysis.page-1)),
    trialReasonsNext:()=>task(()=>run("",0,null,result.analysis.page+1)),
    trialPrev:()=>task(()=>run(filter,result.page-1,focused,result.analysis.page)),
    trialNext:()=>task(()=>run(filter,result.page+1,focused,result.analysis.page)),
    trialSave:save,trialExport:()=>task(async()=>{
      const blob=await post("trial/xlsx",request);
      download(blob,"fin-data-check-贷款试算.xlsx",blob.type);
      notify("已导出逐笔口径、完整预期计划和全部差异。");
    })
  };
  return {render,actions};
}
