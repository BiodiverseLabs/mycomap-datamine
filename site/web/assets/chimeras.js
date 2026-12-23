// The join someone can move: the left end of one parent and the right end of the other, against the real sequence.
{
const box = document.getElementById('join'), cut = box.querySelector('#cut'), made = box.querySelector('#made'), said = box.querySelector('#said');
const rows = [...box.querySelectorAll('.cells')], [left, right, suspect] = rows.map(r => [...r.children].map(c => c.textContent));
const cells = [...made.querySelectorAll('.cells i')], exact = said.innerHTML;
const show = () => {
  const k = +cut.value;
  let wrong = 0;
  cells.forEach((c, i) => {
    c.textContent = (i < k ? left : right)[i];
    const same = c.textContent === suspect[i];
    c.className = same ? (i < k ? 'a' : 'b') : 'wrong';
    wrong += !same;
  });
  const text = wrong ? `${wrong} ${wrong === 1 ? 'base does' : 'bases do'} not fit with the join here. ${k ? k < left.length ? 'Keep looking.' : 'The first parent alone does not explain it.' : 'The second parent alone does not explain it.'}` : '';
  if (text) said.textContent = text; else said.innerHTML = exact;
  cut.setAttribute('aria-valuetext', wrong ? `${wrong} do not fit` : 'an exact fit');
};
cut.addEventListener('input', show);
box.querySelector('.slide').hidden = made.hidden = false;
show();
}
