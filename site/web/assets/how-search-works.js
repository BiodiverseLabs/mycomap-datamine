// The pieces someone can spoil: past five, the sequence is more than 3% different and no longer a match to find.
{
const box = document.getElementById('pieces'), pieces = [...box.querySelectorAll('.blocks button')], tell = box.querySelector('#tell');
const MOST = 5; // differences in 190 bases at 3%
box.querySelector('.blocks').addEventListener('click', e => {
  const piece = e.target.closest('button');
  if (!piece) return;
  piece.setAttribute('aria-pressed', piece.getAttribute('aria-pressed') !== 'true');
  const spoiled = pieces.filter(p => p.getAttribute('aria-pressed') === 'true').length, left = pieces.length - spoiled;
  tell.textContent = spoiled > MOST ? `${spoiled} spoiled pieces need at least ${spoiled} differences. That is over the 3% limit, so this is no longer a match to find.`
    : `${spoiled || 'No'} ${spoiled === 1 ? 'piece is' : 'pieces are'} spoiled, and ${left} still match exactly. ${spoiled === MOST ? 'That is as many as 5 differences can spoil, and the search still finds it.' : `Any one of those ${left} can lead to this sequence.`}`;
});
}
