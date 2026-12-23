// The chart of how many matches lie at each number of bases from the pasted sequence. The search fills in what it lists. The server then
// counts farther, out to where the next cluster shows, and the chart grows.

function distanceChart({ E, F, many, some, styled, ask, redraw }) {
  const counted = new Map(); // what was asked → the counts, or why there are none
  function farther(bases, region, difference, hideErrors) {
    const what = JSON.stringify({ sequence: bases, region, difference, likely_errors: hideErrors ? 'hide' : 'show' });
    if (!counted.has(what)) {
      counted.set(what, undefined);
      ask('distances', what, x => x).catch(e => ({ error: e.message })).then(answer => { counted.set(what, answer); redraw(); });
    }
    return counted.get(what);
  }

  /**
   * `bins` are the matches of the search by bases apart, `upTo` the last one listed, and `length` the bases compared. `line` is the farthest
   * match that merging at `at` percent takes in, or -1, and `merged` how many of each bar it takes in, or null if there is no merged result.
   * `leftOut` is the number of records that the modern view leaves out, here too.
   */
  function draw({ bases, region, difference, hideErrors, bins, merged, upTo, length, line, at, leftOut }) {
    const more = farther(bases, region, difference, hideErrors), widest = bins.length - 1, next = more?.next_cluster;
    const last = !more?.counts ? widest : Math.max(widest, next ? next.to : more.counts.length - 1);
    // The search lists the closest matches only, and the server counts all of them.
    const bars = Array.from({ length: last + 1 }, (_, i) => Math.max(bins[i] || 0, more?.counts?.[i] || 0)), tallest = Math.max(1, ...bars);
    const both = region === 'both', unit = n => both ? many(n, 'match', 'matches') : many(n, 'sequence');
    // What to set merging to so that it takes in each of the next two bars: rounded down, so that typing it does.
    const steps = line < 0 ? [] : bars.map((n, i) => n && i).filter(i => i > line && i <= widest).slice(0, 2);
    const percent = i => (Math.floor(1000 * (1 - i / length) + 1e-9) / 10).toFixed(1);
    const right = i => i > last / 2 ? ' class="left"' : '';
    const one = (n, i) => {
      const taken = merged?.[i] || 0, about = `${unit(n)} at ${many(i, 'base')} apart${taken ? taken === n ? ', all merged' : `: ${F(taken)} merged, ${F(n - taken)} not` : ''}`, listed = i <= widest;
      const kind = [i > widest ? 'far' : i > upTo ? 'off' : i === upTo ? 'last' : '', next && i >= next.from && i <= next.to ? 'next' : '', merged && i === line ? 'edge' : '', steps.includes(i) ? 'step' : '', i % 5 ? '' : 'five'].filter(Boolean).join(' ');
      const inside = `<b>${n ? F(n) : ''}</b><i style="height:${n ? Math.max(3, 60 * Math.sqrt(n / tallest)).toFixed(1) : 0}px">${taken ? `<u style="height:${(100 * taken / n).toFixed(1)}%"></u>` : ''}</i><span>${i}</span>${merged && i === line ? `<em aria-hidden="true"${right(i)}>Merged: ${at}% or closer</em>` : ''}${steps.includes(i) ? `<small title="Merge at ${percent(i)}% to take in this bar">${percent(i)}%</small>` : ''}`;
      return listed ? `<button type="button" data-cut="${i}" class="${kind}" title="${about}" aria-label="${about}.${steps.includes(i) ? ` Merging at ${percent(i)}% takes them in.` : ''} Show up to here.">${inside}</button>` : `<div class="${kind}" title="${about}">${inside}</div>`;
    };
    const names = next?.names.length ? `Specimens there: ${some([...next.names.map(x => styled(x[0])), ...Array(next.name_count - next.names.length).fill('')], 2, 'name')}` : 'No named specimens there';
    const cluster = next ? `<p class="cluster" style="${next.from > last / 2 ? 'right:0;text-align:right' : `left:${(100 * next.from / (last + 1)).toFixed(2)}%`}"><b>Next cluster</b> ${names}</p>` : '';
    const looked = !more ? 'Looking farther, for the next cluster…'
      : more.error ? `The chart could not look farther. ${E(more.error)} <button type="button" class="lk" data-recount>Try again</button>`
      : next ? next.from > widest ? `The list stops at ${many(widest, 'base')}. The next cluster shows from ${many(next.from, 'base')} apart.` : `The next cluster shows from ${many(next.from, 'base')} apart.`
      : `The chart looks out to ${many(last, 'base')} (${Math.round(100 * last / length)}%), and no clear gap with another cluster after it shows.`;
    return `<div class="wrap chart">${merged ? `<p class="halves"><span><i></i>Merged</span><span><i class="not"></i>Not merged</span></p>` : ''}<div class="bins${merged ? ' split' : ''}${last > 20 ? ' dense' : last > 9 ? ' tight' : ''}${next ? ' lined' : line < 0 ? '' : ' marked'}" style="max-width:${59 * (last + 1)}px" role="group" aria-label="Matches by bases apart">${bars.map(one).join('')}${cluster}</div>
<span class="sub">${both ? 'Matches' : 'Sequences'} by bases apart from yours. Choose a number to set your own cutoff. ${looked}${both && more?.counts && last > widest ? ' Past the list, it counts what specimens with both regions have, because a read of one region can’t say how far off the other is.' : ''}${steps.length ? ` To take in the next bar${steps.length > 1 ? 's' : ''}, at the gray line${steps.length > 1 ? 's' : ''}, merge at ${steps.map(i => `${percent(i)}%`).join(' or ')}.` : ''} Bar heights are square roots, so that small groups show.${merged?.some((n, i) => i <= line && n < bars[i]) ? ` The lighter part of a bar left of the dashed line is not merged: less of those matches could be compared${both ? ', such as reads of one region' : ''}, so the same number of bases puts them below ${at}%.` : ''}${leftOut ? ` The ${many(leftOut, 'specimen record')} left out of the modern view ${leftOut === 1 ? 'is' : 'are'} not counted here either.` : ''}</span></div>`;
  }

  return { draw, retry: () => { for (const [what, x] of counted) if (x?.error) counted.delete(what); } };
}
