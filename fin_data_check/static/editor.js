export const RULE_NAMES = {
  not_null: "非空校验", unique: "唯一性校验", range: "数值范围",
  enum: "枚举值", regex: "正则匹配", length: "字符长度",
  foreign_key: "外键校验", cross_table_sum: "跨表对账", custom_sql: "自定义 SQL",
};

function element(tag, text = "", className = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  node.className = className;
  return node;
}

function options(select, items, value) {
  const entries = Array.isArray(items) ? items.map(x => [x, x]) : Object.entries(items);
  const wanted = Array.isArray(value) ? value : value ? [value] : [];
  const selected = new Set();
  // 编辑导入的规则时，不把缺失的表或列静默改成第一项。
  for (const name of wanted) {
    const key = String(name).split(".").pop().toLowerCase();
    const match = entries.find(([id]) => id === name) ||
      entries.find(([id]) => id.toLowerCase() === key);
    if (match) selected.add(match[0]);
    else entries.push([name, name + "（未找到）"]);
  }
  select.replaceChildren();
  for (const [id, title] of entries) {
    const chosen = selected.has(id) || wanted.includes(id);
    const option = new Option(title, id, chosen, chosen);
    if (chosen && !selected.has(id)) option.dataset.missing = "true";
    select.add(option);
  }
  if (!wanted.length && entries.length) select.selectedIndex = 0;
}

function enumText(values) {
  if (!Array.isArray(values)) return "";
  const simple = values.every(x => typeof x === "string" && x.trim() === x &&
    x !== "" && !/[,，\n]/.test(x) && !x.startsWith("["));
  return simple ? values.join("，") : JSON.stringify(values);
}

function parseValues(text) {
  let values;
  try {
    values = text.startsWith("[") ? JSON.parse(text) : text.split(/[,，\n]/).map(x => x.trim()).filter(Boolean);
  } catch {
    throw new Error("请检查枚举值的 JSON 数组格式。");
  }
  if (!values.length || values.some(x => !validScalar(x))) {
    throw new Error("请至少填写一个枚举值，只支持文本、数字和布尔值。");
  }
  return values;
}

function validScalar(value) {
  if (typeof value === "number") return Number.isFinite(value) &&
    (!Number.isInteger(value) || Number.isSafeInteger(value));
  return typeof value === "string" || typeof value === "boolean";
}

function parseExpected(text) {
  let value;
  try {
    value = JSON.parse(text);
  } catch {
    if (/^["[{]/.test(text)) throw new Error("请检查期望值的格式，文本可用英文双引号包裹。");
    return text;
  }
  if (value !== null && !validScalar(value)) throw new Error("期望值只能是单个文本、数字、布尔值或 null。");
  return value;
}

export function createEditor(container, tables, rule) {
  const tableNames = Object.keys(tables);
  const draft = {
    ...rule, values: enumText(rule?.values), expect: JSON.stringify(rule?.expect),
    columns: rule?.columns ?? (rule?.column ? [rule.column] : []),
  };
  const fields = {};
  const body = element("div", "", "wide editor-grid");
  const details = element("details", "", "wide");
  const advanced = element("div", "", "editor-grid");
  details.append(element("summary", "更多设置"), advanced);
  details.open = Boolean(rule?.where || rule?.ref_where || rule?.description || rule?.track_by);

  function field(key, title, { parent = body, wide, choices, multiple, rows, number, placeholder, hint } = {}) {
    const label = element("label", "", wide ? "wide" : "");
    const input = element(choices ? "select" : rows ? "textarea" : "input");
    input.name = key;
    if (choices) {
      if (multiple) { input.multiple = true; input.size = 4; }
      options(input, choices, draft[key]);
    } else {
      if (rows) input.rows = rows;
      if (number) {
        input.type = "number";
        input.step = number === "integer" ? "1" : "any";
        if (number !== "signed") input.min = "0";
      }
      input.placeholder = placeholder || "";
      input.value = draft[key] ?? "";
    }
    label.append(element("span", title), input);
    if (hint) label.append(element("small", hint));
    parent.append(label);
    fields[key] = input;
    return input;
  }

  // 表和列在同一侧联动。尚未加载数据库时也允许手工填写配置。
  function tableFields(key, title, columns) {
    const linked = tableNames.length > 0;
    const table = field(key, title, { choices: linked ? tableNames : null });
    const available = () => Array.isArray(tables[table.value]) ? tables[table.value] : [];
    if (linked) table.addEventListener("change", () => {
      const keys = key === "table" ? ["column", "columns", "group_by", "sum_column"] : ["ref_key", "ref_column"];
      for (const column of keys) delete draft[column];
    });
    for (const [col, label] of columns) {
      const multiple = col === "columns";
      const input = field(col, label, {
        choices: linked ? available() : null, multiple,
        hint: multiple ? (linked ? "按住 Ctrl 或 ⌘ 可选择多列。" : "多列请用逗号分隔。") : "",
      });
      if (linked) table.addEventListener("change", () => options(input, available()));
    }
  }

  function render() {
    const type = fields.type.value;
    const sum = type === "cross_table_sum";
    body.replaceChildren();
    advanced.replaceChildren();
    if (type === "custom_sql") {
      field("sql", "查询语句", { wide: true, rows: 4, placeholder: "SELECT COUNT(*) FROM customer",
        hint: rule?.audit ? "逐行复核。最后一列 fdc_status 必须返回 pass、fail 或 skip。" :
          "支持 SELECT 或 WITH 只读查询，开头可写 -- 或 /* … */ 注释。" });
      if (!rule?.audit) field("expect", "期望值（可选）", { wide: true, placeholder: "留空时要求查询返回 0 行",
        hint: '填写后查询须返回单个值。例如 8、null 或 "正常"。数字文本请加英文双引号。' });
    } else if (sum) {
      tableFields("table", "明细表", [["group_by", "明细分组列"], ["sum_column", "明细金额列"]]);
      field("tolerance", "允许误差（含）", { number: "positive", placeholder: "0" });
      tableFields("ref_table", "汇总表", [["ref_key", "汇总键列"], ["ref_column", "汇总金额列"]]);
    } else {
      const col = type === "unique" ? ["columns", "唯一列或列组合"] : ["column", "校验列"];
      tableFields("table", "数据表", [col]);
      if (type === "foreign_key") tableFields("ref_table", "参照表", [["ref_column", "参照列"]]);
      if (type === "range" || type === "length") {
        const length = type === "length";
        const number = length ? "integer" : "signed";
        field("min", length ? "最小长度" : "最小值（含）", { number, placeholder: "不限" });
        field("max", length ? "最大长度" : "最大值（含）", { number, placeholder: "不限" });
        if (length) field("exact", "固定长度", { number, wide: true, placeholder: "可单独填写，例如 18" });
      }
      if (type === "enum") field("values", "允许的值", { wide: true, rows: 2,
        placeholder: "正常，冻结，销户", hint: "文本用逗号或换行分隔。数字请用 JSON 数组，例如 [1, 2, 3]。" });
      if (type === "regex") field("pattern", "正则表达式", { wide: true, rows: 2,
        placeholder: "^1[3-9][0-9]{9}\\Z", hint: "手机号请用 [0-9] 匹配半角数字，用 \\Z 限定结尾。空值会跳过。" });
    }
    const extra = { parent: advanced, wide: true, rows: 2 };
    field("description", "规则说明", { ...extra, placeholder: "在报告中说明校验目的或处理建议" });
    if (!sum && type !== "unique") {
      field("track_by", "历史定位字段（可选）", { parent: advanced, wide: true, placeholder: "loan_id, period_no",
        hint: "填写能唯一定位记录的结果列名，多列用逗号分隔。留空自动识别常用编号，单值查询按整批对比。" });
    }
    if (type !== "custom_sql") {
      const filter = { ...extra, placeholder: "只填 SQL 条件，例如 status = '正常'" };
      field("where", sum ? "明细筛选条件" : "筛选条件", filter);
      if (sum) field("ref_where", "汇总筛选条件", filter);
    }
  }

  container.replaceChildren();
  field("name", "规则名称", { parent: container, wide: true, placeholder: "例如：客户姓名不能为空" });
  const typeSelect = field("type", "规则类型", { parent: container, choices: RULE_NAMES });
  field("severity", "严重程度", { parent: container, choices: { error: "错误", warn: "警告" } });
  container.append(body, details);
  typeSelect.addEventListener("change", () => {
    for (const input of container.querySelectorAll("[name]")) {
      draft[input.name] = input.multiple ? Array.from(input.selectedOptions, x => x.value) : input.value;
      if (input.name === "column" && (draft.columns?.length ?? 0) <= 1) draft.columns = [input.value];
      if (input.name === "columns" && input.multiple) draft.column = input.value;
    }
    render();
  });
  render();

  return () => {
    const type = typeSelect.value;
    const result = {};
    if (!fields.name.value.trim()) throw new Error("请填写规则名称。");
    for (const input of container.querySelectorAll("[name]")) {
      const key = input.name;
      const value = input.value.trim();
      if (input.querySelector("option:checked[data-missing]")) throw new Error("请重新选择未找到的表或列。");
      if (input.type === "number") {
        if (input.validity.badInput) throw new Error("请填写有效的数字。");
        if (!value) continue;
        const n = input.valueAsNumber;
        const decimal = type === "range" || key === "tolerance";
        if (!Number.isFinite(n) || (!decimal && !validScalar(n))) throw new Error("数字超出可精确表示的范围。");
        if (!input.validity.valid) throw new Error(key === "tolerance" ? "允许误差不能为负数。" : "长度必须是非负整数。");
        // 浏览器可能把略小于 0.01 的输入舍入为 0.01。保留原文交给引擎做精确比较。
        result[key] = decimal && (String(n) !== value || !validScalar(n)) ? value : n;
      } else if (["description", "where", "ref_where"].includes(key)) {
        if (value) result[key] = value;
      } else if (key === "track_by") {
        const keys = value.split(/[,，]/).map(x => x.trim()).filter(Boolean);
        if (keys.length) result[key] = keys;
      } else if (key === "columns") {
        const cols = input.multiple ? Array.from(input.selectedOptions, x => x.value) :
          value.split(/[,，]/).map(x => x.trim()).filter(Boolean);
        if (!cols.length) throw new Error("请至少选择一列用于唯一性校验。");
        if (cols.length === 1) result.column = cols[0];
        else result.columns = cols;
      } else if (key === "values") {
        result.values = parseValues(value);
      } else if (key === "expect") {
        if (value) result.expect = parseExpected(value);
      } else {
        if (!value) throw new Error("请填写或选择" + input.previousElementSibling.textContent + "。");
        result[key] = key === "pattern" ? input.value : value;
      }
    }
    if (type === "range" || type === "length") {
      const { min, max, exact } = result;
      if (min == null && max == null && exact == null) throw new Error("请至少填写一项范围限制。");
      if (Number(min) > Number(max) || exact < min || exact > max) throw new Error("请检查上下限与固定长度是否冲突。");
    }
    if (type === "custom_sql") {
      const query = result.sql.replace(/^(?:(?:--[^\n]*(?:\n|$)|\/\*[\s\S]*?\*\/)\s*)+/, "");
      if (!/^(select|with)\b/i.test(query)) throw new Error("注释后请填写 SELECT 或 WITH 查询。");
    }
    return result;
  };
}
