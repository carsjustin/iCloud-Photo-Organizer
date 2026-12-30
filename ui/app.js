'use strict';
const $ = (s) => document.querySelector(s);
const main = $('main'),
  modal = $('dialog');
const key = '__SESSION_KEY__';
const requests = new Map();
let seq = 0;
window.receive = ({ id, result, error }) => {
  const job = requests.get(id);
  if (!job) return;
  requests.delete(id);
  clearTimeout(job.timer);
  if (error) job.reject(Error(error));
  else job.resolve(result);
};
function rpc(cmd, params = {}) {
  return new Promise((resolve, reject) => {
    const id = ++seq;
    const fail = (error) => {
      const job = requests.get(id);
      if (!job) return;
      clearTimeout(job.timer);
      requests.delete(id);
      reject(error);
    };
    // Only time out the startup handshake. Native pickers and long jobs can
    // legitimately take longer, and we must never replay a write operation.
    const timer = cmd === 'init' ? setTimeout(() => fail(Error('INIT_TIMEOUT')), 20000) : undefined;
    requests.set(id, { resolve, reject, timer });
    try {
      window.nativeSend(key, JSON.stringify({ id, cmd, params })).catch(fail);
    } catch (error) {
      fail(error);
    }
  });
}
const esc = (s) =>
  String(s ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  );
const glyph = {
  folder: 'M3 19V5a1 1 0 0 1 1-1h5l2 2h9a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1ZM3 10h18',
  zip: 'M6 2h9l4 4v16H5V2ZM14 2v5h5M9 3h1m0 3h1m-2 3h1m0 3h1m-2 3h3v4H9Z',
  tune: 'M3 6h5m4 0h9M3 12h10m4 0h4M3 18h3m4 0h11M8 4v4m9 2v4M6 16v4M12 4v4H8V4Zm1 6h4v4h-4Zm-7 6h4v4H6Z',
  progress: 'M12 3a9 9 0 1 1-6.36 2.64M12 7v5l3 2',
  images: 'M7 4h13a1 1 0 0 1 1 1v12H7ZM3 8v13h14M7 15l5-5 5 5 2-2 2 2M17 8h.1',
  chart: 'M3 12h4v9H3ZM10 4h4v17h-4ZM17 8h4v13h-4Z',
  globe: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M3 12h18M12 3a14 14 0 0 1 0 18 14 14 0 0 1 0-18',
  help: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M9.4 9a2.6 2.6 0 1 1 4 2.2Q12 12 12 14m0 3h.01',
  lock: 'M5 10h14v11H5ZM8 10V7a4 4 0 0 1 8 0v3m-4 4v3',
  check: 'M5 12l5 5L20 6',
  right: 'M9 5l7 7-7 7',
  left: 'M15 5l-7 7 7 7',
  search: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0m-2 5 6 6',
  heart: 'M12 21 4 13C-2 5 8 1 12 7c4-6 14-2 8 6Z',
  movie: 'M3 5h13v14H3ZM16 10l5-3v10l-5-3Z',
  pause: 'M8 5v14M16 5v14',
  play: 'M6 4v16l13-8Z',
  plus: 'M5 12h14M12 5v14',
  info: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 11v6m0-10h.01',
  live: 'M18 12a6 6 0 1 1-12 0 6 6 0 1 1 12 0M12 2v1m0 18v1M2 12h1m18 0h1M5 5l.5.5m13 13 .5.5M5 19l.5-.5m13-13L19 5',
};
const icon = (k, n = 19) =>
  k
    ? '<svg aria-hidden="true" width="' +
      n +
      '" height="' +
      n +
      '" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.75" fill="none" stroke-linecap="round" stroke-linejoin="round"><path d="' +
      glyph[k] +
      '"/></svg>'
    : '';
const btn = (action, name, kind = '', symbol = '', disabled = false) =>
  '<button class="' +
  kind +
  '" data-act="' +
  action +
  '" ' +
  (disabled ? 'disabled' : '') +
  '>' +
  icon(symbol) +
  name +
  '</button>';
let state = {},
  en = false,
  page = 'source',
  zones = [],
  exif = false,
  dest = '',
  free = 0,
  timer,
  generation = 0;
let folders = [],
  folder = 0,
  offset = 0,
  choices;
const t = (zh, english) => (en ? english : zh);
const num = (n) => Number(n || 0).toLocaleString(en ? 'en-US' : 'zh-TW');
function bytes(n) {
  let i = 0;
  while (n >= 1000 && i < 5) {
    n /= 1000;
    i++;
  }
  return num(+n.toFixed(i ? 2 : 0)) + ' ' + ['B', 'KB', 'MB', 'GB', 'TB', 'PB'][i];
}
const elapsed = (n) =>
  [Math.floor(n / 3600), Math.floor(n / 60) % 60, n % 60].map((x) => String(x).padStart(2, '0')).join(':');
const labels = () => ({
  source: t('選擇來源', 'Source'),
  settings: t('整理設定', 'Settings'),
  progress: t('整理進度', 'Progress'),
  gallery: t('照片預覽', 'Photos'),
  stats: t('統計資訊', 'Statistics'),
  total: t('媒體檔案', 'Media files'),
  photos: t('照片', 'Photos'),
  videos: t('影片', 'Videos'),
  bytes: t('原始大小', 'Source size'),
  live: t('原況照片配對', 'Live Photo pairs'),
  duplicates: t('重複檔案', 'Duplicate files'),
  favorites: t('喜好項目', 'Favorites'),
  albums: t('相簿', 'Albums'),
  private: t('隱藏或已刪除', 'Hidden or deleted'),
  recovered: t('採用 CSV 日期', 'Dated from CSV'),
  conflicts: t('日期衝突', 'Date conflicts'),
  unknown: t('日期不明', 'Unknown date'),
  ambiguous: t('配對不明', 'Ambiguous matches'),
  done: t('已整理', 'Organized'),
  repaired: t('已補寫拍攝時間', 'Timestamps repaired'),
  errors: t('整理失敗', 'Failed'),
  issues: t('掃描異常紀錄', 'Scan issues'),
  warnings: t('有警告的檔案', 'Files with warnings'),
});
const metric = (...keys) =>
  '<div class="metric">' +
  keys
    .map(
      (k, i) =>
        '<div><b class="' +
        (i ? '' : 'lead') +
        '">' +
        (k === 'bytes' ? bytes(state.stats[k]) : num(state.stats[k])) +
        '</b><small>' +
        labels()[k] +
        '</small></div>',
    )
    .join('') +
  '</div>';
const note = (msg, warn = false) =>
  '<div class="note ' + (warn ? 'warning' : '') + '">' + icon('info', 17) + '<span>' + msg + '</span></div>';
const pathText = (s) => '<div class="path">' + esc(s) + '</div>';
const scroll = (html) => '<section class="scroll"><div class="wrap">' + html + '</div></section>';
const section = (s) => '<div class="section"><h3>' + s + '</h3></div>';
const busy = () => ['scanning', 'organizing', 'verifying'].includes(state.phase);
const finished = () => state.phase === 'complete';
const resetBtn = () => btn('reset', t('重新開始', 'Start over'), 'link', 'plus');
const openBtn = () => btn('open', t('開啟輸出資料夾', 'Open output folder'), 'plain', 'folder');
const pages = { source: 'folder', settings: 'tune', progress: 'progress', gallery: 'images', stats: 'chart' };
function available(k) {
  if (page === k) return true;
  if (k === 'source') return !busy();
  if (k === 'settings') return state.phase === 'ready';
  return finished() && k !== 'settings';
}
function renderShell() {
  document.documentElement.lang = en ? 'en' : 'zh-Hant';
  function nav(...items) {
    return (
      '<nav>' +
      items
        .map(
          (k) =>
            '<button data-act="' +
            k +
            '" ' +
            (k === page ? 'aria-current="step"' : '') +
            (available(k) ? '' : ' disabled') +
            '>' +
            icon(pages[k], 20) +
            labels()[k] +
            (['source', 'settings', 'progress'].indexOf(k) >= 0 &&
            k !== page &&
            (finished() || (k === 'source' && state.stats) || (k === 'settings' && state.dest))
              ? '<span class="check">' + icon('check', 15) + '</span>'
              : '') +
            '</button>',
        )
        .join('') +
      '</nav>'
    );
  }
  $('aside').innerHTML =
    '<div class="brand">' +
    $('#logo').innerHTML +
    '<div>' +
    t('光序', 'LumaSort') +
    '<small>' +
    t('LumaSort', 'iCloud Photo Organizer') +
    '</small></div></div>' +
    '<h3>' +
    t('整理圖庫', 'Organize') +
    '</h3>' +
    nav('source', 'settings', 'progress') +
    '<h3>' +
    t('整理結果', 'Results') +
    '</h3>' +
    nav('gallery', 'stats') +
    '<div class="spacer"></div>' +
    '<label class="lang">' +
    icon('globe', 18) +
    '<select id="language" aria-label="語言 / Language"><option value="zh">繁體中文</option><option value="en" ' +
    (en ? 'selected' : '') +
    '>English</option></select></label>';
  main.innerHTML =
    '<header><h1>' +
    labels()[page] +
    '</h1><button class="small" data-act="help" aria-label="' +
    t('使用說明', 'Help') +
    '">' +
    icon('help', 21) +
    '</button></header>';
}
function welcome() {
  return (
    '<section class="center"><div class="hero">' +
    $('#folderArt').innerHTML +
    '</div><h2>' +
    t('選擇 iCloud 匯出資料', 'Choose your iCloud export') +
    '</h2><p>' +
    t(
      '選取 Apple「資料與隱私權」匯出的照片資料夾，<br>或直接開啟 ZIP 壓縮檔。',
      'Select your photo export from Apple Data &amp; Privacy.<br>Choose a folder or open a ZIP file directly.',
    ) +
    '</p>' +
    '<div class="actions cta">' +
    btn('pickSource', t('選擇資料夾', 'Choose folder'), 'primary', 'folder') +
    btn('pickZip', t('開啟 ZIP', 'Open ZIP'), 'plain', 'zip') +
    '</div>' +
    btn('manual', t('手動輸入路徑', 'Enter a path'), 'link') +
    '</section><div class="row privacy">' +
    icon('lock', 15) +
    t('全程在此裝置處理，原始檔案保持不變。', 'Processed on this device. Your originals stay untouched.') +
    '</div>'
  );
}
function options() {
  const s = state.stats;
  const toggle = (k, label, hint = '') =>
    '<label class="between"><span>' +
    label +
    (hint ? '<small>' + hint + '</small>' : '') +
    '</span><input class="toggle" type="checkbox" id="' +
    k +
    '" ' +
    (choices[k] ? 'checked' : '') +
    (k === 'repair' && !exif ? ' disabled' : '') +
    '></label>';
  const select = (k, label, list) =>
    '<label class="between">' +
    label +
    '<select id="' +
    k +
    '">' +
    list
      .map(
        ([id, name]) =>
          '<option value="' +
          esc(id) +
          '" ' +
          (id === choices[k] ? 'selected' : '') +
          '>' +
          esc(name) +
          '</option>',
      )
      .join('') +
    '</select></label>';
  return (
    scroll(
      metric('photos', 'videos', 'bytes') +
        '<div class="between"><span class="path ellipsis" title="' +
        esc(state.src) +
        '">' +
        esc(state.src) +
        '</span>' +
        btn('details', t('分析詳情', 'Details'), 'link') +
        '</div>' +
        (s.issues || s.warnings || s.ambiguous
          ? note(t('部分資料需要確認，請查看分析詳情。', 'Some items need review. See details.'), true)
          : '') +
        '<div class="section"><h3>' +
        t('儲存位置', 'Destination') +
        '</h3>' +
        btn('manualDest', t('輸入路徑', 'Enter a path'), 'link') +
        '</div>' +
        '<div class="group"><div class="between"><span>' +
        (dest
          ? pathText(dest) +
            '<small>' +
            t('可用空間 ', 'Free ') +
            bytes(free) +
            ' · ' +
            t('會另建 LumaSort 子資料夾', 'Creates a LumaSort subfolder') +
            '</small>'
          : t('選擇新圖庫的儲存位置', 'Choose where to save your new library')) +
        '</span>' +
        btn('pickDest', dest ? t('更改', 'Change') : t('選擇資料夾', 'Choose folder'), 'plain', 'folder') +
        '</div></div>' +
        (dest && free < s.bytes
          ? note(t('空間不足，請選擇其他位置。', 'Not enough space. Choose another location.'), true)
          : dest && free < s.bytes + s.largest + Math.max(1e9, s.total * 4096)
            ? note(
                t(
                  '剩餘空間較少。請為暫存檔、報告及 JPEG 副本預留空間。',
                  'Limited free space. Leave room for temporary files, reports and additional JPEGs.',
                ),
                true,
              )
            : '') +
        section(t('整理方式', 'Organization')) +
        '<div class="group">' +
        select('layout', t('資料夾分類', 'Folder structure'), [
          ['month', t('年 / 月', 'Year / Month')],
          ['year', t('年', 'Year')],
          ['flat', t('不分年月', 'No date folders')],
        ]) +
        select(
          'zone',
          t('日期換算時區', 'Time zone'),
          zones.map((z) => [z, z]),
        ) +
        toggle(
          'repair',
          t('補齊拍攝時間', 'Repair missing timestamps'),
          exif
            ? t('保留原始拍攝時間，缺少時才補寫至副本。', 'Only fills missing metadata on copies.')
            : t('找不到 ExifTool', 'ExifTool unavailable'),
        ) +
        toggle('albums', t('匯出相簿與喜好項目清單', 'Export albums and favorites as CSV')) +
        toggle('duplicates', t('將重複檔案另存到 Duplicates', 'Separate duplicates into Duplicates')) +
        toggle('rename', t('在檔名前加上拍攝日期與時間', 'Prefix filenames with date and time')) +
        toggle(
          'jpeg',
          t('另外建立 JPEG 相容副本', 'Also create compatible JPEG copies'),
          t(
            '適用於 HEIC、HEIF 和 AVIF，會增加儲存空間用量。',
            'For HEIC, HEIF and AVIF. Requires extra storage.',
          ),
        ) +
        '</div>' +
        note(
          t(
            '已標記為隱藏或刪除的項目會另存於 Private，不會出現在預覽。',
            'Items flagged hidden or deleted go to Private and stay out of previews.',
          ),
        ),
    ) +
    '<footer>' +
    btn('reset', t('更換來源', 'Change source'), 'link') +
    '<span class="spacer"></span>' +
    btn('run', t('開始整理', 'Organize'), 'primary', '', !dest || free < s.bytes) +
    '</footer>'
  );
}
function progress() {
  const scan = ['interrupted', 'scanning'].includes(state.phase),
    s = state.stats;
  const stopped = !busy() && !finished();
  let title = finished()
    ? t('圖庫整理完成', 'Library organized')
    : stopped
      ? t('工作已停止', 'Task stopped')
      : scan
        ? t('正在分析圖庫', 'Analyzing library')
        : t('正在整理圖庫', 'Organizing library');
  if (state.phase === 'verifying') title = t('正在重新驗證副本', 'Verifying copies');
  if (state.audit)
    title = state.audit.failed
      ? t('驗證發現異常', 'Verification found issues')
      : t('副本驗證完成', 'Copies verified');
  if (!state.audit && finished() && s.errors) title = t('整理完成，部分檔案失敗', 'Completed with errors');
  const actions = finished()
    ? openBtn() + btn('gallery', t('預覽照片', 'Preview photos'), 'primary', 'images')
    : stopped
      ? resetBtn() + btn(scan ? 'resumeScan' : 'run', t('繼續', 'Resume'), 'primary', 'play')
      : btn(
          'cancel',
          state.phase === 'verifying'
            ? t('停止驗證', 'Stop verification')
            : t('停止並儲存進度', 'Stop and save'),
          'plain',
        ) + btn('pause', t('暫停', 'Pause'), 'primary', 'pause');
  return (
    '<section class="center"><div class="status"><div class="heading ' +
    (finished() ? 'success' : '') +
    '">' +
    icon(finished() ? 'check' : scan ? 'search' : 'progress', 42) +
    '</div><h2>' +
    title +
    '</h2>' +
    (busy()
      ? '<div id="meter" role="status"></div>'
      : finished()
        ? metric('done', 'repaired', 'errors') +
          btn('stats', t('查看統計資訊', 'View statistics'), 'link', 'chart')
        : '<p>' +
          t(
            '請維持來源與儲存位置不變，再繼續工作。',
            'Keep the source and destination unchanged before resuming.',
          ) +
          '</p>') +
    auditNote() +
    pathText(state.dest || state.src) +
    (state.message ? note(esc(state.message), true) : '') +
    (finished() && (s.issues || s.errors || s.warnings)
      ? note(
          t('有異常或警告，請查看統計資訊與報告。', 'Check Statistics and reports for issues and warnings.'),
          true,
        )
      : '') +
    '<div class="actions">' +
    actions +
    '</div></div></section>' +
    (finished() ? '<footer>' + resetBtn() + '</footer>' : '')
  );
}
function meter() {
  const p = state.progress || {},
    n = p.current || 0;
  const stages = {
    verify: t('讀取檔案並比對 SHA-256', 'Reading files and comparing SHA-256'),
    discover: t('搜尋照片與影片', 'Finding media'),
    hash: t('檢查檔案與拍攝資訊', 'Checking files and metadata'),
    match: t('比對 CSV 與原況照片', 'Matching CSV and Live Photos'),
    plan: t('規劃分類資料夾', 'Planning folders'),
    copy: t('複製並驗證檔案', 'Copying and verifying'),
    report: t('產生清單與報告', 'Generating reports'),
  };
  let title = state.canceling
    ? t('正在儲存進度…', 'Saving progress…')
    : state.paused
      ? t('已暫停', 'Paused')
      : stages[p.stage] || t('準備中…', 'Preparing…');
  const pc = p.total ? Math.floor((n * 100) / p.total) : 0;
  $('#meter').innerHTML =
    '<p>' +
    title +
    '</p><div class="bar ' +
    (p.total || state.paused ? '' : 'unknown') +
    '" role="progressbar" aria-label="' +
    title +
    '" ' +
    (p.total ? 'aria-valuenow="' + pc + '"' : '') +
    '><i style="width:' +
    (p.total ? pc : 30) +
    '%"></i></div>' +
    '<div class="between"><b>' +
    (p.total ? pc + '% · ' + num(n) + ' / ' + num(p.total) : n ? num(n) : '') +
    '</b><span class="muted">' +
    elapsed(p.elapsed || 0) +
    '</span></div><small class="ellipsis">' +
    esc(p.detail || ' ') +
    '</small>';
  const button = $('[data-act=pause]');
  button.innerHTML = state.paused ? icon('play') + t('繼續', 'Resume') : icon('pause') + t('暫停', 'Pause');
  button.disabled = $('[data-act=cancel]').disabled = state.canceling;
}
function table(keys) {
  return (
    '<table>' +
    keys.map((k) => '<tr><td>' + labels()[k] + '</td><td>' + num(state.stats[k]) + '</td></tr>').join('') +
    '</table>'
  );
}
const analysisKeys = [
  'live',
  'duplicates',
  'albums',
  'favorites',
  'private',
  'recovered',
  'unknown',
  'conflicts',
  'ambiguous',
  'warnings',
  'issues',
];
function auditNote() {
  const a = state.audit;
  if (!a) return '';
  const failed = a.failed
    ? t('，異常 ', ' with issues ') +
      num(a.failed) +
      t(' 個。請核對 Files.csv 中的 ID ', ' files. Check IDs in Files.csv ') +
      a.examples.join(', ')
    : t('，全部相符。', ', all matched.');
  return note(
    t('已比對副本 ', 'Checked ') + num(a.checked) + t(' 個，共 ', ' copies, ') + bytes(a.bytes) + failed,
    !!a.failed,
  );
}
function statistics() {
  return (
    scroll(
      metric('photos', 'videos', 'bytes') +
        section(t('整理結果', 'Results')) +
        table(['done', 'repaired', 'errors']) +
        auditNote() +
        btn('askVerify', t('重新驗證副本', 'Verify copies again'), 'link', 'check', !state.stats.done) +
        section(t('圖庫分析', 'Library analysis')) +
        table(analysisKeys) +
        note(
          t(
            '原況照片的照片與影片分開計數。報告包含私人檔案路徑，分享前請先檢查。',
            'Live Photos count as two files. Reports include private paths. Review before sharing.',
          ),
        ) +
        section(t('輸出位置', 'Output')) +
        pathText(state.dest),
    ) +
    '<footer>' +
    resetBtn() +
    '<div class="spacer"></div>' +
    btn('reports', t('開啟報告資料夾', 'Open reports'), 'plain', 'folder') +
    btn('gallery', t('預覽照片', 'Photos'), 'primary') +
    '</footer>'
  );
}
async function gallery(g) {
  if (!folders.length) folders = await rpc('folders');
  if (g !== generation) return;
  if (!folders.length) {
    main.insertAdjacentHTML(
      'beforeend',
      '<section class="center"><p>' +
        t('沒有可預覽的公開項目。', 'No non-private media to preview.') +
        '</p>' +
        btn('stats', labels().stats, 'link') +
        '</section>',
    );
    return;
  }
  const [name, count] = folders[folder];
  const rows = await rpc('page', { folder: name, offset });
  if (g !== generation) return;
  const items = rows
    .map((r, i) => {
      const file = esc(r.output.split('/').pop()),
        video = r.kind === 'video';
      const badges =
        icon(r.favorite ? 'heart' : '', 14) + icon(r.pair ? 'live' : '', 14) + icon(video ? 'movie' : '', 14);
      return (
        '<button data-index="' +
        i +
        '" title="' +
        file +
        '"><div class="tile">' +
        icon(video ? 'movie' : 'images', 30) +
        (badges ? '<span class="badge">' + badges + '</span>' : '') +
        '</div><span class="ellipsis">' +
        file +
        '</span></button>'
      );
    })
    .join('');
  main.insertAdjacentHTML(
    'beforeend',
    '<div class="between tools">' +
      icon('folder') +
      '<select id="folder" aria-label="' +
      t('分類資料夾', 'Folder') +
      '">' +
      folders
        .map(
          ([f, n], i) =>
            '<option value="' +
            i +
            '" ' +
            (i === folder ? 'selected' : '') +
            '>' +
            esc(f) +
            ' (' +
            num(n) +
            ')</option>',
        )
        .join('') +
      '</select>' +
      '<div class="row"><small>' +
      num(offset + 1) +
      '–' +
      num(offset + rows.length) +
      ' / ' +
      num(count) +
      '</small>' +
      btn('prev', t('上一頁', 'Prev'), 'small', 'left', !offset) +
      btn('next', t('下一頁', 'Next'), 'small', 'right', offset + 24 >= count) +
      '</div></div>' +
      '<section class="scroll"><div class="gallery">' +
      items +
      '</div></section><footer>' +
      openBtn() +
      '<div class="spacer"></div>' +
      btn('stats', labels().stats, 'primary', 'chart') +
      '</footer>',
  );
  $('.gallery').onclick = async (ev) => {
    const item = ev.target.closest('button');
    if (!item) return;
    const r = rows[item.dataset.index];
    show(t('讀取中…', 'Loading…'), '');
    const image = await rpc('thumb', { id: r.id, large: true });
    if (!modal.open || g !== generation) return;
    modal.className = 'preview';
    show(
      '',
      (image
        ? '<img src="data:image/jpeg;base64,' + image + '" alt="">'
        : '<p>' +
          t('無法顯示縮圖，請從輸出資料夾查看檔案。', 'No preview. View this file in the output folder.') +
          '</p>') +
        pathText(r.output) +
        '<small>' +
        esc(r.date.replace('T', ' ')) +
        '</small>',
      openBtn(),
      true,
    );
  };
  // One decode at a time. Abandon the queue immediately on page or folder change.
  for (const [i, r] of rows.entries()) {
    if (g !== generation) break;
    const data = await rpc('thumb', { id: r.id });
    if (data && g === generation)
      $('[data-index="' + i + '"] .tile').insertAdjacentHTML(
        'afterbegin',
        '<img alt="" src="data:image/jpeg;base64,' + data + '">',
      );
  }
}
function show(title, html, extra = '', preview = false) {
  modal.className = preview ? 'preview' : '';
  modal.innerHTML =
    (title ? '<h3>' + title + '</h3>' : '') +
    html +
    '<div class="actions">' +
    extra +
    btn('close', t('關閉', 'Close'), extra ? 'plain' : 'primary') +
    '</div>';
  if (!modal.open) modal.showModal();
}
function failure(e) {
  show(t('無法完成操作', 'Unable to continue'), '<p>' + esc(e.message || e) + '</p>');
}
function draw() {
  clearTimeout(timer);
  const g = ++generation;
  renderShell();
  if (page === 'gallery') {
    gallery(g).catch(failure);
    return;
  }
  main.insertAdjacentHTML(
    'beforeend',
    { source: welcome, settings: options, progress, stats: statistics }[page](),
  );
  if (busy()) {
    meter();
    timer = setTimeout(poll, 350);
  }
}
function update(next) {
  state = next;
  page = state.phase === 'welcome' ? 'source' : state.phase === 'ready' ? 'settings' : 'progress';
  if (state.phase === 'welcome') {
    folders = [];
    folder = offset = 0;
    dest = '';
    free = 0;
    choices = {
      zone: 'Asia/Taipei',
      layout: 'month',
      rename: false,
      albums: true,
      duplicates: false,
      repair: exif,
      jpeg: false,
    };
  }
  if (!choices)
    choices = state.options || {
      zone: 'Asia/Taipei',
      layout: 'month',
      rename: false,
      albums: true,
      duplicates: false,
      repair: exif,
      jpeg: false,
    };
  draw();
  if (page === 'source' && state.message) failure(state.message);
}
async function poll() {
  const g = generation;
  try {
    const next = await rpc('state');
    if (g !== generation) return;
    if (next.phase !== state.phase) return update(next);
    state = next;
    meter();
    timer = setTimeout(poll, 450);
  } catch (e) {
    failure(e);
  }
}
function askReset() {
  show(
    t('重新開始？', 'Start over?'),
    '<p>' +
      t(
        '這會清除本機分析索引及續作進度。來源與已輸出的檔案都會保留。',
        'Clears this local index and resume point. Original and output files are kept.',
      ) +
      '</p>',
    btn('confirmReset', t('清除進度', 'Clear progress'), 'plain danger'),
  );
}
async function act(a) {
  if (a === 'retry') return start();
  if (a === 'close') {
    modal.close();
    return;
  }
  if (a === 'help') {
    show(
      t('使用光序', 'Using LumaSort'),
      '<p>' +
        t(
          '1. 若有多個 ZIP 分包，將它們放在同一個資料夾後選取該資料夾。請勿同時放入解壓縮副本。\n\n2. 分析後選擇輸出位置與時區。已有拍攝時間的檔案會保留原值，其餘優先使用 CSV。\n\n3. 大型圖庫建議使用 NTFS 或 exFAT，預留額外空間。作業期間請勿更動來源，可停止後續作。\n\n4. 完成後在照片預覽切換資料夾，到統計資訊開啟報告。',
          '1. For multiple ZIP parts select their containing folder. Avoid including extracted copies too.\n\n2. Choose an output location and time zone. Existing capture times take priority over CSV.\n\n3. Use NTFS or exFAT with spare space for large libraries. Keep originals unchanged. Stop and resume as needed.\n\n4. Browse folders in Photos and open reports in Statistics.',
        ) +
        '</p>',
    );
    return;
  }
  if (a === 'askVerify') {
    show(
      t('重新驗證副本？', 'Verify copies again?'),
      '<p>' +
        t(
          '逐一讀取已完成的副本及相容 JPEG，比對整理時記錄的 SHA-256。大型圖庫可能需要數小時。停止驗證後需從頭驗證。',
          'Reads all completed copies and compatible JPEGs and compares SHA-256 against the saved hashes. Large libraries may take hours. A stopped verification must restart.',
        ) +
        '</p>',
      btn('verify', t('開始驗證', 'Verify'), 'primary'),
    );
    return;
  }
  if (a === 'verify') {
    modal.close();
    return update(await rpc('verify'));
  }
  if (a === 'details') {
    const issues = await rpc('issues');
    const list = issues.length
      ? section(t('掃描異常（最多顯示 10 筆）', 'Scan issues (first 10)')) +
        issues.map(([p, r]) => '<p>' + esc(r) + '</p>' + pathText(p)).join('')
      : '';
    show(
      t('分析詳情', 'Analysis details'),
      table(['total', ...analysisKeys]) +
        list +
        note(
          t(
            '數量以檔案計算。日期衝突採用檔案內的時間。掃描異常會列在 Reports/Issues.csv。',
            'Counts refer to files. Embedded dates win conflicts. See Reports/Issues.csv after organizing.',
          ),
        ),
    );
    return;
  }
  if (a === 'manualDest') {
    show(
      t('儲存位置', 'Destination'),
      '<input id="destPath" type="text" autocomplete="off" aria-label="Path" placeholder="D:&#92;Photos">',
      btn('setDest', t('選擇', 'Select'), 'primary'),
    );
    $('#destPath').focus();
    return;
  }
  if (a === 'manual') {
    show(
      t('輸入來源路徑', 'Enter source path'),
      '<input id="path" type="text" autocomplete="off" aria-label="Path" placeholder="D:&#92;iCloud Photos">',
      btn('scan', t('分析圖庫', 'Analyze'), 'primary'),
    );
    $('#path').focus();
    return;
  }
  if (a === 'reset' || (a === 'source' && page !== 'source')) return askReset();
  if (a === 'confirmReset') {
    modal.close();
    return update(await rpc('reset'));
  }
  if (a in pages) {
    page = a;
    draw();
    return;
  }
  if (a === 'next' || a === 'prev') {
    offset += a === 'next' ? 24 : -24;
    draw();
    return;
  }
  if (a === 'reports' || a === 'open') return rpc('open', { reports: a === 'reports' });
  if (a === 'cancel' || a === 'pause') {
    clearTimeout(timer);
    ++generation;
    await rpc(a);
    return poll();
  }
  if (a === 'run') return update(await rpc('run', { options: choices, path: dest }));
  if (a === 'resumeScan') return update(await rpc('scan'));
  if (a === 'pickDest' || a === 'setDest') {
    const path =
      a === 'setDest'
        ? $('#destPath').value.trim().replace(/^"|"$/g, '')
        : await rpc('pick', { mode: 'folder', title: t('選擇儲存位置', 'Choose destination') });
    if (path) {
      free = await rpc('destination', { path });
      dest = path;
      modal.close();
      const y = $('.scroll').scrollTop;
      draw();
      $('.scroll').scrollTop = y;
    }
    return;
  }
  if (['pickSource', 'pickZip', 'scan'].includes(a)) {
    const path =
      a === 'scan'
        ? $('#path').value.trim().replace(/^"|"$/g, '')
        : await rpc('pick', {
            mode: a === 'pickZip' ? 'zip' : 'folder',
            title: t('選擇 iCloud 匯出資料', 'Choose iCloud export'),
          });
    if (path) {
      modal.close();
      update(await rpc('scan', { path }));
    }
  }
}
let handling = false;
document.addEventListener('click', async (ev) => {
  const b = ev.target.closest('button[data-act]');
  if (!b || b.disabled || handling) return;
  handling = true;
  try {
    await act(b.dataset.act);
  } catch (e) {
    failure(e);
  } finally {
    handling = false;
  }
});
document.addEventListener('change', async ({ target: x }) => {
  try {
    if (x.id === 'language') {
      await rpc('language', { value: x.value });
      en = x.value === 'en';
      draw();
    } else if (x.id === 'folder') {
      folder = Number(x.value);
      offset = 0;
      draw();
    } else if (x.id in choices) choices[x.id] = x.type === 'checkbox' ? x.checked : x.value;
  } catch (e) {
    failure(e);
  }
});
document.addEventListener('keydown', (ev) => {
  if (ev.key === 'Enter' && ev.target.id === 'destPath') $('[data-act=setDest]').click();
  if (ev.key === 'Enter' && ev.target.id === 'path') $('[data-act=scan]').click();
  if (ev.key === 'F5' || (ev.ctrlKey && ev.key === 'r')) ev.preventDefault();
});
for (const name of ['dragover', 'drop']) document.addEventListener(name, (ev) => ev.preventDefault());
async function start() {
  main.innerHTML =
    '<section class="center" role="status"><h2>光序 LumaSort</h2><p>正在連線到本機程序… Connecting…</p></section>';
  try {
    if (typeof window.nativeSend !== 'function') throw Error('NO_DESKTOP_BRIDGE');
    const initial = await rpc('init');
    en = initial.lang === 'en';
    exif = initial.exif;
    zones = initial.zones;
    update(initial);
  } catch (error) {
    const missing = error.message === 'NO_DESKTOP_BRIDGE';
    main.innerHTML =
      '<section class="center" role="alert"><h2>無法啟動光序</h2><p>' +
      (missing
        ? '請完整解壓縮後，執行 LumaSort.exe 開啟程式。<br>Extract the entire ZIP and open LumaSort.exe.'
        : '未能完成初始化，請重試或重新開啟 LumaSort.exe。<br>Initialization failed. Retry or reopen LumaSort.exe.') +
      '</p><p>' +
      esc(error.message) +
      '</p><div class="actions cta">' +
      btn('retry', '重試 / Retry', 'primary') +
      '</div></section>';
  }
}
start();
