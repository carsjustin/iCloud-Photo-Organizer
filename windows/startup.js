// Embedded by the Windows host only for --startup-test. Drive the real controls,
// including the desktop RPCs, without opening a browser debugging port.
(async (source) => {
  const find = (s) => document.querySelector(s);
  const visible = (s) => {
    const el = find(s);
    return el && el.getBoundingClientRect().width > 0 && el.getBoundingClientRect().height > 0;
  };
  async function waitFor(step, check) {
    const until = Date.now() + 30000;
    while (!check()) {
      const error = find('[role=alert], dialog[open] p');
      if (error || Date.now() >= until) throw Error(step + ': ' + (error?.innerText || 'timeout'));
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    await window.startupReport(step);
  }
  try {
    await waitFor('home', () => visible('[data-act=pickSource]') && find('#language')?.value === 'zh');
    const language = find('#language');
    language.value = 'en';
    language.dispatchEvent(new Event('change', { bubbles: true }));
    await waitFor('language', () => find('[data-act=pickSource]')?.innerText.trim() === 'Choose folder');
    find('[data-act=manual]').click();
    await waitFor('input', () => visible('dialog[open] #path'));
    find('#path').value = source;
    find('[data-act=scan]').click();
    await waitFor('scan', () => visible('#layout') && find('#layout').value === 'month');
    if (!find('#repair:enabled') || find('.metric b')?.innerText.trim() !== '1') {
      throw Error('Expected ExifTool and one photo');
    }
    await window.startupReport('passed');
  } catch (e) {
    await window.startupReport('failed: ' + e.message);
  }
})(__TEST_DIRECTORY__);
