const prefix = "nthu-food:favorite:";
const changeEvent = "nthu-food:favorites-changed";
const mapsPrefix = "https://www.google.com/maps/search/?";

function parseFavorite(value) {
  try {
    const item = JSON.parse(value);
    if (typeof item?.id === "string" && typeof item.name === "string" &&
        typeof item.location === "string" && Number.isFinite(item.savedAt)) {
      return item;
    }
  } catch {
    // A malformed entry does not affect the other favorites.
  }
  return null;
}

function isFavorite(id) {
  try {
    return parseFavorite(localStorage.getItem(prefix + id))?.id === id;
  } catch {
    return false;
  }
}

function readFavorites() {
  const favorites = [];
  try {
    for (let index = 0; index < localStorage.length; index++) {
      const key = localStorage.key(index);
      if (!key?.startsWith(prefix)) continue;
      const item = parseFavorite(localStorage.getItem(key));
      if (item && key === prefix + item.id) favorites.push(item);
    }
  } catch {
    return favorites;
  }
  return favorites.sort((a, b) => b.savedAt - a.savedAt || a.id.localeCompare(b.id));
}

function updateFavorite(item, saved, status) {
  try {
    const key = prefix + item.id;
    if (saved) {
      localStorage.setItem(key, JSON.stringify({ ...item, savedAt: Date.now() }));
    } else {
      localStorage.removeItem(key);
    }
  } catch {
    status.textContent = "瀏覽器無法更新收藏，請確認網站資料儲存功能已開啟。";
    return;
  }
  status.textContent = "";
  window.dispatchEvent(new CustomEvent(changeEvent, { detail: item.id }));
}

function renderList(content, favorites, onRemove) {
  if (favorites.length === 0) {
    const prompt = document.createElement("p");
    prompt.className = "favorite-empty";
    prompt.textContent = "還沒有收藏。點餐廳的星號就能加入。";
    content.replaceChildren(prompt);
    return;
  }
  const list = document.createElement("ul");
  list.className = "favorite-list";
  for (const item of favorites) {
    const row = document.createElement("li");
    const details = document.createElement("div");
    const name = document.createElement("strong");
    name.textContent = item.name;
    if (typeof item.url === "string" && item.url.startsWith(mapsPrefix)) {
      const link = document.createElement("a");
      link.href = item.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.append(name);
      details.append(link);
    } else {
      details.append(name);
    }
    const location = document.createElement("span");
    location.textContent = item.location;
    details.append(location);
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "favorite-toggle";
    remove.setAttribute("aria-label", `取消收藏 ${item.name}`);
    remove.title = "取消收藏";
    remove.textContent = "★";
    remove.onclick = () => onRemove(item);
    row.append(details, remove);
    list.append(row);
  }
  content.replaceChildren(list);
}

function renderDrawFilter(content, ids, setStateValue) {
  const label = document.createElement("label");
  label.className = "favorite-draw-filter";
  const toggle = document.createElement("input");
  toggle.type = "checkbox";
  toggle.setAttribute("role", "switch");
  toggle.checked = ids !== null;
  label.append(toggle, "只推薦已收藏餐廳");
  content.append(label);
  let last = JSON.stringify(ids);
  const sync = () => {
    const next = toggle.checked ? readFavorites().map(item => item.id).sort() : null;
    const signature = JSON.stringify(next);
    if (signature === last) return;
    last = signature;
    setStateValue("ids", next);
  };
  toggle.onchange = sync;
  return sync;
}

export default function ({ parentElement, data, setStateValue, setTriggerValue }) {
  const root = parentElement.querySelector(".restaurant-favorites");
  const content = document.createElement("div");
  const status = document.createElement("p");
  status.className = "favorite-storage-status";
  status.setAttribute("role", "status");
  root.replaceChildren(content, status);

  const item = data?.restaurant;
  // Signed-in components are server-controlled. Never mirror their data in guest storage.
  if (Array.isArray(data?.items)) {
    renderList(content, data.items, entry => setTriggerValue("action", {remove: entry.id}));
    const guests = readFavorites();
    if (guests.length) {
      const merge = document.createElement("button");
      merge.type = "button";
      merge.className = "favorite-toggle";
      merge.textContent = "匯入訪客收藏";
      merge.onclick = () => setTriggerValue("action", {import: guests.map(entry => entry.id)});
      status.textContent = "只加入此瀏覽器中符合目前餐廳名單的收藏，原本的訪客清單會保留。";
      root.append(merge);
    }
    return;
  }
  let refresh;
  if (item) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "favorite-toggle";
    button.setAttribute("aria-label", `收藏 ${item.name}`);
    const account = typeof data.saved === "boolean";
    button.onclick = () => {
      if (account) setTriggerValue("action", data.saved ? "remove" : "add");
      else updateFavorite(item, !isFavorite(item.id), status);
    };
    content.append(button);
    refresh = () => {
      const saved = account ? data.saved : isFavorite(item.id);
      button.setAttribute("aria-pressed", String(saved));
      button.textContent = saved ? "★ 已收藏" : "☆ 收藏";
    };
  } else if (data?.drawFilter) {
    refresh = renderDrawFilter(content, data.ids, setStateValue);
  } else {
    refresh = () => renderList(content, readFavorites(), entry => updateFavorite(entry, false, status));
  }

  const onChange = (event) => {
    if (!item || event.detail === item.id) refresh();
  };
  const onStorage = (event) => {
    if (event.key === null || (item ? event.key === prefix + item.id : event.key.startsWith(prefix))) {
      refresh();
    }
  };
  refresh();
  if (typeof data?.saved === "boolean") return;
  window.addEventListener(changeEvent, onChange);
  window.addEventListener("storage", onStorage);
  return () => {
    window.removeEventListener(changeEvent, onChange);
    window.removeEventListener("storage", onStorage);
  };
}
