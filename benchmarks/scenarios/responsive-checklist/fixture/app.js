const KEY = 'adl-checklist-v1';
let items = JSON.parse(localStorage.getItem(KEY) || '[]');
function render() {
  const list = document.querySelector('ul'); list.replaceChildren();
  items.forEach((item, index) => {
    const li = document.createElement('li');
    const toggle = document.createElement('input'); toggle.type = 'checkbox'; toggle.checked = item.done;
    toggle.onchange = () => { item.done = toggle.checked; render(); }; // seeded persistence defect
    const label = document.createElement('span'); label.textContent = item.text;
    li.append(toggle, label); list.append(li);
  });
}
document.querySelector('form').onsubmit = event => {
  event.preventDefault(); const input = document.querySelector('form input');
  items.push({text: input.value, done: false}); localStorage.setItem(KEY, JSON.stringify(items));
  input.value = ''; render();
};
render();
