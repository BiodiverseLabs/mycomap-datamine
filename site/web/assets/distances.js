// The chart of how many matches have each number of differences from the pasted sequence. The search fills in what it lists. The server then
// counts farther, out to where the next cluster shows, and the chart grows.

/**
 * How the gray lines' percentages are written so that none covers another, however narrow the bars are: each on a row of its own, from its line
 * to the right, or to the left where the chart ends too soon. The line whose label the other one would run into is the shorter of the two.
 * `steps` are the bars the lines follow, one or two, and `last` is the last bar.
 */
function linesOf(steps, last) {
  const left = steps.map(i => last - i < .15 * (last + 1));
  return steps.map((i, at) => ({ left: left[at], high: steps.length > 1 && at === (left[0] ? 1 : 0) }));
}

/**
 * What to set merging to, in percent, so that it takes in the matches with `edits` differences: what that many cost over the `length` bases
 * pasted. If all of them were compared over less and fall below that, it is what the closest of them has: `best`, when any is listed. It is
 * rounded down to what the box holds, so that it does take them in.
 */
function mergeFor(edits, length, best = 100) {
  return Math.max(50, Math.floor(10 * Math.min(100 * (1 - edits / length), best) + 1e-7) / 10);
}

/**
 * The bar that the dashed line follows: the last one that merging at `at` percent is meant to take in, because at least half of it is merged or
 * because choosing it would set that much or more. A few matches of the next bar can be alike enough too. That bar keeps its gray line.
 * `bars` are the matches by number of differences, `merged` how many of each are, or null while that isn't known, and `percents` what each bar sets.
 */
function lineOf(bars, merged, percents, at) {
  return bars.findLastIndex((n, i) => n > 0 && (percents[i] >= at || (merged?.[i] || 0) >= n / 2));
}

/**
 * The last bar that can be merged: how far the search looks, `widest`. It lists only so many of the closest matches, but the server adds up the
 * others too. A saved result has only its list: `edits` are the differences of the matches in it, of `total`.
 */
function reachOf(edits, total, widest, isSaved) {
  return isSaved && edits.length < total ? Math.max(0, ...edits) : widest;
}

/**
 * Whether merging at `at` percent can take in matches that are not listed. `beyond` is the fewest differences that one of those can have, or null
 * if all are listed. They are compared over `length` bases, and a few more where the match has extra ones.
 */
function goesPast(beyond, length, at) {
  return beyond !== null && 100 * (1 - beyond / (1.1 * length)) >= at;
}

function distanceChart({ E, F, many, some, styled, ask, redraw }) {
  const counted = new Map(); // what was asked → the counts, or why there are none
  function farther(bases, region, difference, hideErrors, hideOthers) {
    const what = JSON.stringify({ sequence: bases, region, difference, likely_errors: hideErrors ? 'hide' : 'show', non_fungi: hideOthers ? 'hide' : 'show' });
    if (!counted.has(what)) {
      counted.set(what, undefined);
      ask('distances', what, x => x).catch(e => ({ error: e.message })).then(answer => { counted.set(what, answer); redraw(); });
    }
    return counted.get(what);
  }

  /**
   * `bins` are the matches of the search by number of differences, `upTo` the last one listed, and `length` the bases compared. `line` is the farthest
   * match that merging at `at` percent takes in, or -1 if there is none, `best` how alike the closest match of each bar is, and `merged` how many of each bar it takes in, or null if there is no merged result.
   * While the server adds up what is merged, `merged` is null, and `line` is -2.
   * `reach` is the last bar that can be merged, and `cutShort` how many are listed of how many, if that isn't all.
   * `leftOut` is whether the modern view leaves out any specimen, here too.
   */
  function draw({ bases, region, difference, hideErrors, hideOthers, bins, best, merged, upTo, length, line, at, reach, cutShort, leftOut, isSaved, isWhole }) {
    const more = farther(bases, region, difference, hideErrors, hideOthers), widest = bins.length - 1, next = more?.next_cluster;
    const last = !more?.counts ? widest : Math.max(widest, next ? next.to : more.counts.length - 1);
    // The search lists the closest matches only, and the server counts all of them. Of a list that was cut short, only the server's counts are right:
    // a specimen's ITS1 can be listed without its ITS2 there, and then looks closer than both are.
    const bars = Array.from({ length: last + 1 }, (_, i) => Math.max(cutShort && more?.counts ? merged?.[i] || 0 : bins[i] || 0, more?.counts?.[i] || 0)), tallest = Math.max(1, ...bars);
    // The server knows the closest match of every bar, also past the list.
    const closest = Array.from({ length: last + 1 }, (_, i) => Math.max(best[i] || 0, more?.closest?.[i] || 0) || undefined);
    const both = region === 'both', unit = n => both ? many(n, 'match', 'matches') : many(n, 'sequence');
    const sets = bars.map((_, i) => mergeFor(i, length, closest[i]));
    if (line !== -1) { const last = lineOf(bars.slice(0, reach + 1), merged, sets, at); line = last < 0 ? Math.max(0, line) : last; }
    // The next two bars that merging could take in.
    const steps = line < 0 ? [] : bars.map((n, i) => n && i).filter(i => i > line && i <= reach).slice(0, 2);
    const percent = i => sets[i].toFixed(1);
    const lines = linesOf(steps, last);
    const right = i => i > last / 2 ? ' class="back"' : '';
    const one = (n, i) => {
      const taken = merged?.[i] || 0, about = `${unit(n)} with ${many(i, 'difference')}${taken ? taken === n ? ', all merged' : `: ${F(taken)} merged, ${F(n - taken)} not` : ''}`, listed = i <= reach;
      const kind = [i > reach ? 'far' : i > upTo ? 'off' : '', next && i >= next.from && i <= next.to ? 'next' : '', i === line ? 'last' : '', merged && i === line ? 'edge' : '', steps.includes(i) ? `step${lines[steps.indexOf(i)].high ? ' high' : ''}` : '', i % 5 ? '' : 'five'].filter(Boolean).join(' ');
      const inside = `<b>${n ? F(n) : ''}</b><i style="height:${n ? Math.max(3, 60 * Math.sqrt(n / tallest)).toFixed(1) : 0}px">${taken ? `<u style="height:${(100 * taken / n).toFixed(1)}%"></u>` : ''}</i><span>${i}</span>${merged && i === line ? `<em aria-hidden="true"${right(i)}>Merged: ${at}%<span> or closer</span></em>` : ''}${steps.includes(i) ? `<small${lines[steps.indexOf(i)].left ? ' class="back"' : ''} title="Merge at ${percent(i)}% to take in this bar">${percent(i)}%</small>` : ''}`;
      return listed ? `<button type="button" data-merge-to="${i}" data-at="${percent(i)}" class="${kind}" title="${about}. Select to merge at ${percent(i)}% or closer." aria-label="${about}. Merge at ${percent(i)}% or closer." aria-pressed="${i === line}">${inside}</button>` : `<div class="${kind}" title="${about}, past what this search ${isSaved ? 'lists' : 'looks at'}">${inside}</div>`;
    };
    const names = next?.names.length ? `Specimens there: ${some([...next.names.map(x => styled(x[0])), ...Array(next.name_count - next.names.length).fill('')], 2, 'name')}` : 'No named specimens there';
    const wide = 59 * (last + 1);
    const cluster = next ? `<p class="cluster" style="max-width:${wide}px;${next.from > last / 2 ? 'text-align:right' : `padding-left:min(${(100 * next.from / (last + 1)).toFixed(2)}%, ${59 * next.from}px)`}"><b>Next cluster</b> ${names}</p>` : '';
    const looked = !more ? 'Looking farther, for the next cluster…'
      : more.error ? `The chart could not look farther. ${E(more.error)} <button type="button" class="lk" data-recount>Try again</button>`
      : next ? next.from > widest && isSaved && !cutShort ? `The list stops at ${many(widest, 'difference')}. The next cluster shows from ${many(next.from, 'difference')}.` : `The next cluster shows from ${many(next.from, 'difference')}.`
      : `The chart looks out to ${many(last, 'difference')} (${Math.round(100 * last / length)}%), and no clear gap with another cluster after it shows.`;
    return `<div class="wrap chart">${merged ? `<p class="halves"><span><i></i>Merged</span><span><i class="not"></i>Not merged</span></p>` : ''}${cluster}<div class="bins${merged ? ' split' : ''}${last > 20 ? ' dense' : last > 9 ? ' tight' : ''}${line < 0 ? '' : ' marked'}" style="max-width:${wide}px" role="group" aria-label="Matches by number of differences">${bars.map(one).join('')}</div>
<span class="sub">${both ? 'Matches' : 'Sequences'} by number of differences from yours. Choose a bar or its number to merge up to there. ${cutShort ? `<b>The list stops at the closest ${F(cutShort[0])} of ${F(cutShort[1])} matches${isSaved && isWhole ? '.</b> The merged result counts all of them. At another percentage, it counts only those listed' : isSaved ? `,</b> so ${reach < last ? 'the bars past it can’t be merged' : 'not all of them can be merged'}` : '.</b> The merged result counts all of them'}. ` : ''}${!isSaved && reach < last ? `This search looks up to ${many(reach, 'difference')}, so the bars past that can’t be merged. ` : ''}${looked}${both && more?.counts && last > reach ? ' Past the list, it counts what specimens with both regions have, because a read of one region can’t say how far off the other is.' : ''}${steps.length ? ` To take in the next bar${steps.length > 1 ? 's' : ''}, at the gray line${steps.length > 1 ? 's' : ''}, merge at ${steps.map(i => `${percent(i)}%`).join(' or ')}.` : ''} Bar heights are square roots, so that small groups show.${merged?.some((n, i) => i <= line && n < bars[i]) ? ` The lighter part of a bar left of the dashed line is not merged: less of those matches could be compared${both ? ', such as reads of one region' : ''}, so the same number of differences puts them below ${at}%.` : ''}${merged?.some((n, i) => i > line && n) ? ' The darker part of a bar right of it is merged already.' : ''}${leftOut ? ' The records left out above are not counted here either.' : ''}</span></div>`;
  }

  return { draw, forget: () => counted.clear(), retry: () => { for (const [what, x] of counted) if (x?.error) counted.delete(what); } };
}
