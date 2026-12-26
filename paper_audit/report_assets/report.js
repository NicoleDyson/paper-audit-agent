const entries = [...document.querySelectorAll('details.entry')];
const toggles = [...document.querySelectorAll('[data-state]')];
const query = document.querySelector('#query');
const expand = document.querySelector('#expand');
const printable = document.querySelector('#print');
let filter = 'all';
function syncButton() {
  const visible = entries.filter(row => !row.hidden);
  const open = visible.length > 0 && visible.every(row => row.open);
  expand.disabled = !visible.length;
  expand.title = open ? '全部收起' : '全部展开';
  expand.setAttribute('aria-label', expand.title);
  expand.dataset.open = String(open);
  document.querySelector('#empty').hidden = !!visible.length;
}
function update() {
  const needle = query.value.trim().toLowerCase();
  toggles.forEach(t => t.setAttribute('aria-pressed', String(t.dataset.state === filter)));
  for (const row of entries) {
    const match = filter === 'all' || row.dataset.kind === filter ||
      (filter === 'pending' && row.dataset.kind !== 'match') ||
      (filter === 'changed' && row.dataset.change !== 'unchanged');
    row.hidden = !match || !row.dataset.query.toLowerCase().includes(needle);
  }
  syncButton();
}
toggles.forEach(t => t.addEventListener('click', () => {
  filter = t.dataset.state === filter ? 'all' : t.dataset.state;
  update();
}));
query.addEventListener('input', update);
entries.forEach(row => row.addEventListener('toggle', syncButton));
expand.addEventListener('click', () => {
  const open = expand.dataset.open !== 'true';
  entries.forEach(row => { if (!row.hidden) row.open = open; });
  syncButton();
});
let restore = null;
window.addEventListener('beforeprint', () => {
  if (restore) return;
  restore = entries.map(row => ({hidden: row.hidden, open: row.open}));
  entries.forEach(row => { row.hidden = false; row.open = true; });
});
window.addEventListener('afterprint', () => {
  if (!restore) return;
  entries.forEach((row, i) => Object.assign(row, restore[i]));
  restore = null;
  syncButton();
});
printable.addEventListener('click', () => window.print());
document.documentElement.classList.add('ready');
update();
