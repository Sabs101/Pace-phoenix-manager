// Pure case-table parsing, validation, and bounded range expansion.
export const MAX_CASES = 500;
const NUMBER_SOURCE = "[+-]?(?:[0-9]+(?:\\.[0-9]*)?|\\.[0-9]+)(?:[eE][+-]?[0-9]+)?";
const DECIMAL = new RegExp("^" + NUMBER_SOURCE + "$");
const RANGE = new RegExp("^(" + NUMBER_SOURCE + ")\\s+to\\s+(" + NUMBER_SOURCE + ")\\s+by\\s+(" + NUMBER_SOURCE + ")$", "i");
export const isNumber = value => DECIMAL.test(String(value ?? "").trim()) && Number.isFinite(Number(value));
const isId = name => /^id$/i.test(name);
const limit = () => new Error("That makes more than 500 cases. Split the sweep into smaller runs.");

function namesOf(columns, allowId = false) {
  if (!Array.isArray(columns) || !columns.length) throw new Error("Name at least one parameter.");
  const names = columns.map(c => String(c ?? "").trim());
  if (names.some(c => !c)) throw new Error("Name every parameter column or remove unused columns.");
  if (names.some(c => /[,\t\r\n"]/.test(c))) throw new Error("Parameter names cannot contain commas, quotes, tabs or line breaks.");
  if (!allowId && names.some(isId)) throw new Error("ID is reserved for case numbers. Remove that parameter column.");
  const keys = names.map(n => isId(n) ? "ID" : n);
  if (new Set(keys).size !== keys.length) throw new Error("Parameter names must be unique.");
  return names;
}

export function validateTable(columns, rows) {
  const names = namesOf(columns);
  if (!Array.isArray(rows) || !rows.length) throw new Error("Add at least one case.");
  if (rows.length > MAX_CASES) throw limit();
  const data = rows.map((row, i) => {
    if (!Array.isArray(row) || row.length !== names.length) throw new Error("Case " + i + " must have exactly " + names.length + " values.");
    return row.map((value, j) => {
      const v = String(value ?? "").trim();
      if (!isNumber(v)) throw new Error("Case " + i + ": " + names[j] + " needs a finite number.");
      return v;
    });
  });
  return {columns: names, rows: data};
}

// Excel can quote a CSV cell even if the name or numeric value has no comma.
function parseLine(line, separator, lineNumber) {
  const cells = [];
  let cell = "", quoted = false, closed = false;
  const bad = () => new Error("Invalid quoting on line " + lineNumber + ".");
  for (let i=0; i<line.length; i++) {
    const c = line[i];
    if (quoted) {
      if (c === '"') {
        if (line[i+1] === '"') { cell += '"'; i++; }
        else { quoted = false; closed = true; }
      } else cell += c;
    } else if (c === separator) {
      cells.push(cell.trim()); cell = ""; closed = false;
    } else if (closed) {
      if (!/\s/.test(c)) throw bad();
    } else if (c === '"') {
      if (cell.trim()) throw bad();
      cell = ""; quoted = true;
    } else cell += c;
  }
  if (quoted) throw bad();
  cells.push(cell.trim());
  return cells;
}

export function parseSweepTable(text, currentColumns) {
  const lines = String(text).replace(/^\uFEFF/, "").split(/\r\n|\n|\r/).filter(line => line.trim());
  if (!lines.length) throw new Error("The case table is empty.");
  if (lines.length > MAX_CASES + 1) throw limit();
  const separator = lines[0].includes("\t") ? "\t" : ",";
  const records = lines.map((line,i) => parseLine(line, separator, i+1));
  const header = !records[0].every(isNumber);
  let names;
  if (header) {
    names = namesOf(records.shift(), true);
    if (names.some(isNumber)) throw new Error("The first row must contain all parameter names or all numeric values.");
  } else names = namesOf(currentColumns);
  if (!records.length) throw new Error("The table needs at least one data row.");
  if (records.length > MAX_CASES) throw limit();
  records.forEach((row,i) => {
    if (row.length !== names.length) throw new Error("Row " + (i + (header ? 2 : 1)) + " has " + row.length + " values; expected " + names.length + ". Include a header if your columns have changed.");
  });
  const keep = names.map((name,i) => isId(name) ? -1 : i).filter(i => i >= 0);
  return validateTable(keep.map(i => names[i]), records.map(row => keep.map(i => row[i])));
}

export function combine(text) {
  const lines = String(text).split(/\r?\n/).filter(l => l.trim());
  if (!lines.length) throw new Error("Write at least one parameter.");
  const axes = [];
  let total = 1;
  for (const line of lines) {
    const m = line.match(/^\s*([^=:]+?)\s*[=:]\s*(.+?)\s*$/);
    if (!m) throw new Error("Write each line as a parameter name, an equals sign, then values.");
    const name = m[1].trim(), range = m[2].match(RANGE);
    namesOf([...axes.map(a => a[0]), name]);
    let values;
    if (range) {
      const [a, b, by] = range.slice(1).map(Number);
      if (![a,b,by].every(Number.isFinite) || by === 0 || (b !== a && Math.sign(b-a) !== Math.sign(by))) {
        throw new Error("Use a non-zero step toward the end of the range for " + name + ".");
      }
      const ratio = (b === a ? 0 : (b-a)/by);
      const n = Math.floor(ratio + 1e-9) + 1;
      if (!Number.isFinite(n) || n > Math.floor(MAX_CASES/total)) throw limit();
      values = Array.from({length:n}, (_,i) => {
        const raw = a+i*by, rounded = Number(raw.toPrecision(15));
        return String(Math.abs(rounded-raw) <= Math.abs(by)*1e-9 ? rounded : raw);
      });
      if (new Set(values).size !== values.length) throw new Error("The step for " + name + " is too small for numeric precision.");
    } else {
      values = m[2].split(/[,\s]+/).filter(Boolean);
      if (!values.length || values.some(v => !isNumber(v))) throw new Error(name + " has a value that isn't a finite number.");
      if (values.length > Math.floor(MAX_CASES/total)) throw limit();
    }
    axes.push([name, values]);
    total *= values.length;
  }
  let rows = [[]];
  for (const [, values] of axes) rows = rows.flatMap(r => values.map(v => [...r, v]));
  return validateTable(axes.map(([name]) => name), rows);
}
