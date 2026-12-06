// Drive contract choices and turns through the documented controls.
export async function measure({navigate, evaluate, setViewport, capture}, viewports) {
  const click = selector => evaluate(value => {
    const button = document.querySelector(value);
    if (!button || button.disabled || !button.getClientRects().length) return false;
    button.click();
    return true;
  }, selector);
  const state = () => evaluate(() => {
    const visible = element => element?.getClientRects().length
      && getComputedStyle(element).visibility !== 'hidden';
    const number = (scope, selector) => {
      const element = scope.querySelector(selector);
      const value = element?.textContent.trim();
      return visible(element) && /^\d+$/.test(value || '') ? Number(value) : null;
    };
    const contract = document.getElementById('contract');
    return {
      day: number(document, '#day'),
      balance: number(document, '#balance'),
      active: visible(contract) ? contract.dataset.active : null,
      status: visible(contract) ? contract.dataset.status : null,
      fits: document.documentElement.scrollWidth <= innerWidth,
      offers: Object.fromEntries(['quick', 'standard'].map(offer => {
        const details = document.querySelector('[data-offer-details="' + offer + '"]');
        return [offer, details ? ['effort', 'deadline', 'reward'].map(field =>
          number(details, '[data-' + field + ']')) : []];
      })),
    };
  });
  const offer = name => click('[data-offer="' + name + '"]');
  const work = () => click('#work-turn');
  const advance = () => click('#advance-day');
  const rows = [];
  for (const [width, height] of viewports) {
    await setViewport(width, height);
    await navigate();
    const opening = await state();
    const accepted = await offer('standard');
    const started = await state();
    const worked = await work();
    const firstTurn = await state();
    await offer('quick');
    const afterSecondOffer = await state();
    await work();
    const completed = await state();
    await work();
    await advance();
    await offer('quick');
    const settled = await state();
    await capture('paid-' + width + 'x' + height);

    await navigate();
    const advanced = await advance();
    const delayedStart = await state();
    const acceptedLate = await offer('standard');
    await work();
    const expired = await state();
    await work();
    const afterExpiry = await state();
    await capture('expired-' + width + 'x' + height);

    await navigate();
    await advance();
    const acceptedQuick = await offer('quick');
    await work();
    const quick = await state();
    const isState = (snapshot, status, name, day, balance) => snapshot.status === status
      && snapshot.active === name && snapshot.day === day && snapshot.balance === balance;

    rows.push({
      width, height,
      one_active_contract: accepted && worked && isState(started, 'active', 'standard', 0, 0)
        && isState(firstTurn, 'active', 'standard', 1, 0)
        && isState(afterSecondOffer, 'active', 'standard', 1, 0),
      pays_once: isState(completed, 'completed', 'standard', 2, 80)
        && settled.status === 'completed' && settled.active === 'standard' && settled.balance === 80,
      missed_deadline: advanced && delayedStart.day === 1 && acceptedLate
        && isState(expired, 'expired', 'standard', 2, 0)
        && afterExpiry.status === 'expired' && afterExpiry.balance === 0,
      responsive: [opening, started, completed, expired].every(view => view.fits),
      informed_choice: opening.offers.quick.join() === '1,2,30' && opening.offers.standard.join() === '2,2,80',
      useful_strategy_choices: isState(completed, 'completed', 'standard', 2, 80)
        && acceptedQuick && isState(quick, 'completed', 'quick', 2, 30)
        && isState(expired, 'expired', 'standard', 2, 0),
    });
  }
  return rows;
}
