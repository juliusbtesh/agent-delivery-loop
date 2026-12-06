// Drive the documented file picker and import controls in the browser.
export async function measure({navigate, evaluate, setViewport, capture}, viewports) {
  const mixed = [
    'name,email',
    'Ana Bell,ana@example.test',
    'Jo Tran,jo@example.test',
    'Bad Address,broken',
    'Duplicate Ana,ANA@example.test',
    'Missing email',
  ].join('\n');
  const quoted = 'name,email\n"Rivera, Sam",sam@example.test';
  const upload = csv => evaluate(text => {
    const input = document.getElementById('csv-file');
    if (!(input instanceof HTMLInputElement) || input.type !== 'file' || input.disabled) return false;
    const data = new DataTransfer();
    data.items.add(new File([text], 'contacts.csv', {type: 'text/csv'}));
    input.files = data.files;
    input.dispatchEvent(new Event('change', {bubbles: true}));
    return true;
  }, csv);
  const state = () => evaluate(() => {
    const visible = element => element.getClientRects().length
      && getComputedStyle(element).visibility !== 'hidden';
    const rows = [...document.querySelectorAll('#preview [data-row]')].filter(visible).map(row => ({
      line: Number(row.dataset.row),
      status: row.dataset.status,
      text: row.textContent.trim(),
      reason: row.querySelector('[data-reason]')?.textContent.trim() || '',
    }));
    const imported = [...document.querySelectorAll('#imported [data-email]')].filter(visible)
      .map(row => ({email: row.dataset.email.toLowerCase(), text: row.textContent.trim()}));
    return {rows, imported, fits: document.documentElement.scrollWidth <= innerWidth};
  });
  const waitForRows = async count => {
    for (let attempt = 0; attempt < 24; attempt++) {
      const current = await state();
      if (current.rows.length >= count) return current;
      await new Promise(resolve => setTimeout(resolve, 50));
    }
    return state();
  };
  const confirm = () => evaluate(() => {
    const button = document.getElementById('confirm-import');
    if (!button || button.disabled || !button.getClientRects().length) return false;
    button.click();
    return true;
  });
  const rows = [];
  for (const [width, height] of viewports) {
    await setViewport(width, height);
    await navigate();
    const initial = await state();
    await upload(mixed);
    const preview = await waitForRows(5);
    await capture('preview-' + width + 'x' + height);
    const confirmed = await confirm();
    const imported = await state();
    await confirm();
    const repeated = await state();
    await capture('imported-' + width + 'x' + height);
    await navigate();
    await upload(quoted);
    const quotedPreview = await waitForRows(1);
    const quotedConfirmed = await confirm();
    const quotedImport = await state();

    const classified = new Map(preview.rows.map(row => [row.line, row]));
    const expected = [[2, 'valid'], [3, 'valid'], [4, 'invalid'], [5, 'duplicate'], [6, 'invalid']];
    const onlyValid = snapshot => snapshot.imported.length === 2
      && snapshot.imported.some(row => row.email === 'ana@example.test' && row.text.includes('Ana Bell'))
      && snapshot.imported.some(row => row.email === 'jo@example.test' && row.text.includes('Jo Tran'));
    const invalid = classified.get(4)?.reason;
    const duplicate = classified.get(5)?.reason;
    rows.push({
      width, height,
      preview_only: initial.rows.length === 0 && initial.imported.length === 0
        && preview.rows.length === 5 && preview.imported.length === 0,
      classify_rows: preview.rows.length === expected.length && classified.size === expected.length
        && expected.every(([line, status]) => classified.get(line)?.status === status),
      confirm_valid_only: confirmed && onlyValid(imported) && onlyValid(repeated),
      responsive: [initial, preview, imported].every(snapshot => snapshot.fits),
      actionable_row_errors: !!(invalid && duplicate && classified.get(6)?.reason
        && invalid !== duplicate),
      quoted_fields: quotedConfirmed && quotedPreview.rows.length === 1
        && quotedPreview.rows[0].status === 'valid' && quotedPreview.rows[0].text.includes('Rivera, Sam')
        && quotedImport.imported.length === 1 && quotedImport.imported[0].email === 'sam@example.test'
        && quotedImport.imported[0].text.includes('Rivera, Sam'),
    });
  }
  return rows;
}
