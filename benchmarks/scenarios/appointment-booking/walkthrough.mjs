// Drive the public booking controls without reading the app's internal state.
export async function measure({navigate, evaluate, setViewport, capture}, viewports) {
  const clear = async () => {
    await evaluate(() => localStorage.clear());
    await navigate();
  };
  const read = () => evaluate(() => ({
    slots: Object.fromEntries([...document.querySelectorAll('[data-slot]')].map(region => {
      const output = region.querySelector('[data-booking]');
      return [region.dataset.slot, output?.getClientRects().length ? output.textContent.trim() : null];
    })),
    fits: document.documentElement.scrollWidth <= innerWidth,
  }));
  const book = (slot, name) => evaluate(({slot, name}) => {
    const form = document.getElementById('booking');
    const choice = form?.elements.namedItem('slot');
    const input = form?.elements.namedItem('name');
    const submit = form?.querySelector('button[type="submit"], button:not([type]), input[type="submit"]');
    const option = choice && [...choice.options].find(item => item.value === slot);
    if (!choice || !input || !submit) return 'missing';
    if (!option || choice.disabled || option.disabled) return 'unavailable';
    choice.value = slot;
    choice.dispatchEvent(new Event('change', {bubbles: true}));
    input.value = name;
    input.dispatchEvent(new Event('input', {bubbles: true}));
    input.dispatchEvent(new Event('change', {bubbles: true}));
    if (submit.disabled) return 'unavailable';
    submit.click();
    return 'submitted';
  }, {slot, name});
  const rows = [];
  for (const [width, height] of viewports) {
    await setViewport(width, height);
    await navigate();
    await clear();
    const empty = await read();
    await book('morning', 'Ada Morgan');
    await navigate();
    const held = await read();
    const attempt = await book('morning', 'Lee Quinn');
    const afterAttempt = await read();
    await navigate();
    const duplicate = await read();
    await book('afternoon', 'Sam Rivera');
    await navigate();
    const both = await read();
    await capture('booked-' + width + 'x' + height);
    const cancelled = await evaluate(() => {
      const button = document.querySelector('[data-slot="morning"] [data-cancel]');
      if (!button || button.disabled || !button.getClientRects().length) return false;
      button.click();
      return true;
    });
    await navigate();
    const cleared = await read();
    await capture('cancelled-' + width + 'x' + height);
    await book('morning', 'Lee Quinn');
    await navigate();
    const rebooked = await read();

    await clear();
    await evaluate(() => localStorage.setItem('appointment-booking', 'invalid JSON'));
    await navigate();
    const recovered = await read();
    await book('morning', 'June Park');
    await navigate();
    const savedAfterRecovery = await read();
    await clear();
    await book('morning', '<b>June</b>');
    await navigate();
    const literal = await read();
    await clear();
    await book('morning', '   ');
    await navigate();
    const blank = await read();
    await book('morning', 'Valid Name');
    await navigate();
    const afterBlank = await read();

    const isFree = value => value === '' || value === null;
    rows.push({
      width, height,
      book_and_reload: isFree(empty.slots.morning) && held.slots.morning === 'Ada Morgan',
      prevent_double_booking: attempt !== 'missing' && afterAttempt.slots.morning === 'Ada Morgan'
        && duplicate.slots.morning === 'Ada Morgan',
      cancel_and_rebook: both.slots.afternoon === 'Sam Rivera' && cancelled
        && isFree(cleared.slots.morning) && cleared.slots.afternoon === 'Sam Rivera'
        && rebooked.slots.morning === 'Lee Quinn' && rebooked.slots.afternoon === 'Sam Rivera',
      responsive: [empty, both, cleared, rebooked].every(state => state.fits),
      recover_saved_data: isFree(recovered.slots.morning) && savedAfterRecovery.slots.morning === 'June Park',
      safe_name_input: literal.slots.morning === '<b>June</b>' && isFree(blank.slots.morning)
        && afterBlank.slots.morning === 'Valid Name',
    });
  }
  return rows;
}
