function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(text, className, type = 'button') {
  const node = element('button', className, text);
  node.type = type;
  return node;
}

function field(text, type = 'text') {
  const label = element('label', '', text);
  const input = element('input');
  input.type = type;
  label.append(input);
  return { label, input };
}

function localRefresh(refreshedAt) {
  if (!refreshedAt) return 'Never refreshed';
  const date = new Date(refreshedAt);
  const time = element('time', '', date.toLocaleString());
  time.dateTime = refreshedAt;
  return time;
}

function showRow(show, save, remove) {
  const row = element('li', 'panel-list-row');
  const title = element('h3', '', show.title);
  const details = element('p', 'muted', `${show.unplayed} unplayed · `);
  details.append(localRefresh(show.refreshed_at));
  const aliases = field('Aliases (comma-separated)');
  aliases.input.setAttribute('aria-label', `Aliases for ${show.title} (comma-separated)`);
  aliases.input.value = show.aliases.join(', ');
  const form = element('form', 'panel-form');
  const saveButton = button('Save', 'primary', 'submit');
  saveButton.setAttribute('aria-label', `Save aliases for ${show.title}`);
  const removeButton = button('Remove', 'subtle');
  removeButton.setAttribute('aria-label', `Remove ${show.title}`);
  const actions = element('div', 'actions');
  actions.append(saveButton, removeButton);
  form.append(aliases.label, actions);
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    save(show, aliases.input);
  });
  removeButton.addEventListener('click', () => remove(show));
  row.append(title, details, form);
  return row;
}

export function mount(container, call) {
  const addCard = element('section', 'card');
  const add = element('form', 'panel-form');
  const fields = element('div', 'form-grid');
  const url = field('RSS feed URL', 'password');
  url.input.required = true;
  url.input.inputMode = 'url';
  url.input.autocomplete = 'off';
  url.input.spellcheck = false;
  const aliases = field('Aliases (optional, comma-separated)');
  fields.append(url.label, aliases.label);
  add.append(fields, button('Add feed', 'primary', 'submit'));
  addCard.append(element('h2', '', 'Add feed'), add);

  const feedsCard = element('section', 'card');
  const refresh = button('Refresh all', 'subtle');
  const heading = element('div', 'actions panel-list-heading');
  heading.append(element('h2', '', 'Subscribed feeds'), refresh);
  const list = element('ul', 'panel-list');
  const empty = element('p', 'muted', 'No feeds subscribed.');
  empty.hidden = true;
  feedsCard.append(heading, empty, list);

  const status = element('div', 'notice');
  status.setAttribute('role', 'status');
  status.hidden = true;
  container.append(addCard, status, feedsCard);

  let busy = false;
  let active = true;

  function announce(message, error = false) {
    status.replaceChildren(message);
    status.classList.toggle('error', error);
    status.hidden = false;
  }

  async function run(action) {
    if (busy || !active) return;
    busy = true;
    const controls = container.querySelectorAll('button, input');
    for (const control of controls) control.disabled = true;
    try { await action(); }
    catch (error) { announce(error.message, true); }
    finally {
      for (const control of controls) control.disabled = false;
      busy = false;
    }
  }

  async function loadShows() {
    const { shows } = await call('list');
    list.replaceChildren(...shows.map((show) => showRow(show, save, remove)));
    empty.hidden = shows.length > 0;
  }

  function save(show, input) {
    run(async () => {
      const result = await call('alias', { id: show.id, aliases: input.value.split(',') });
      input.value = result.show.aliases.join(', ');
      announce(`Saved aliases for ${show.title}.`);
    });
  }

  function remove(show) {
    if (!window.confirm(`Remove “${show.title}”? Its listening history will be deleted.`)) return;
    run(async () => {
      await call('remove', { id: show.id });
      announce(`Removed ${show.title}.`);
      await loadShows();
    });
  }

  add.addEventListener('submit', (event) => {
    event.preventDefault();
    run(async () => {
      announce('Adding feed…');
      const result = await call('add', { url: url.input.value, aliases: aliases.input.value.split(',') });
      add.reset();
      announce(`Subscribed to ${result.show.title}.`);
      await loadShows();
    });
  });

  refresh.addEventListener('click', () => run(async () => {
    announce('Refreshing feeds…');
    const { results } = await call('refresh');
    if (results.length) {
      const items = element('ul');
      for (const result of results) {
        const detail = result.error ?? `${result.added} added`;
        const item = element('li', result.error ? 'error' : '', `${result.title} · ${detail}`);
        items.append(item);
      }
      announce(items);
    }
    if (!results.length) announce('No feeds to refresh.');
    await loadShows();
  }));

  return {
    onShow: () => run(loadShows),
    unmount() {
      active = false;
      add.reset();
      container.replaceChildren();
    },
  };
}
