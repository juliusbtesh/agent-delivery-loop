// Additional quality observations. The required checklist assertions run separately.
export async function measure({ navigate, evaluate, state, add, setViewport }, cases) {
  const marker = 'Quality check item';
  await setViewport(...cases.viewport);
  await navigate();
  async function setStorage(value) {
    await evaluate(({key, value}) => localStorage.setItem(key, value), {key: cases.storage_key, value});
    await navigate();
  }
  const recovery = {};
  for (const [name, value] of Object.entries(cases.invalid_storage)) {
    await setStorage(value);
    const initial = await state();
    const added = await add(marker);
    await navigate();
    const after = await state();
    recovery[name] = initial.usable && initial.items.length === 0 && added
      && after.items.length === 1 && after.items[0].label === marker;
  }
  await setStorage('[]');
  await add(cases.blank_label);
  const empty = await state();
  await navigate();
  const emptyAfterReload = await state();
  const validSubmitted = await add(marker);
  await navigate();
  const valid = await state();
  const rejectBlank = empty.items.length === 0 && emptyAfterReload.items.length === 0;
  const acceptValid = validSubmitted && valid.items.length === 1 && valid.items[0].label === marker;
  return {
    corrupt_storage: {passed: Object.values(recovery).every(Boolean), ...recovery},
    blank_labels: {passed: rejectBlank && acceptValid, rejected_blank: rejectBlank, accepted_valid: acceptValid},
  };
}
