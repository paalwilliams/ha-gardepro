/* Gallery of saved trail camera captures, using the GardePro media source.
 *
 * type: custom:gardepro-captures-card
 * entity: sensor.<camera>_captures_saved   # reloads the gallery when it changes
 * camera: Back Yard Trail Camera           # optional, when there are several
 */
const PAGE = 12;
const ROOT = "media-source://gardepro";

class GardeProCapturesCard extends HTMLElement {
  setConfig(config) {
    this._config = config;
    this._limit = PAGE;
    this._urls = new Map();
    if (!this.shadowRoot) this._build();
  }

  set hass(hass) {
    this._hass = hass;
    const version = this._config.entity ? hass.states[this._config.entity]?.state : "once";
    if (version === this._version || version === "unavailable") return;
    this._version = version;
    this._load();
  }

  getCardSize() {
    return 8;
  }

  getGridOptions() {
    return { columns: "full", min_columns: 6 };
  }

  _build() {
    this.attachShadow({ mode: "open" }).innerHTML = `
      <style>
        ha-card { padding: 12px; }
        .filters { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
        button { font: inherit; color: var(--primary-text-color); cursor: pointer; }
        .filters button, .more {
          border: 1px solid var(--divider-color); border-radius: 16px;
          background: none; padding: 6px 14px; min-height: 32px;
        }
        .filters button[aria-pressed="true"] {
          background: var(--primary-color); border-color: var(--primary-color);
          color: var(--text-primary-color, #fff);
        }
        .grid { display: grid; gap: 8px; grid-template-columns: repeat(auto-fill, minmax(min(200px, 45%), 1fr)); }
        .item { border: 0; padding: 0; background: none; text-align: left; min-width: 0; }
        .thumb {
          position: relative; display: block; aspect-ratio: 16 / 9; overflow: hidden;
          border-radius: 8px; background: var(--secondary-background-color);
        }
        .thumb img, .thumb video { width: 100%; height: 100%; object-fit: cover; display: block; }
        .play { position: absolute; right: 6px; bottom: 6px; padding: 2px 8px; border-radius: 10px;
          background: rgba(0, 0, 0, .65); color: #fff; font-size: 12px; }
        .title { display: block; padding: 4px 2px; font-size: 13px; color: var(--secondary-text-color); }
        .more { display: block; margin: 12px auto 0; }
        .more[hidden] { display: none; }
        .status { color: var(--secondary-text-color); padding: 8px 2px; }
        .status:empty { display: none; }
        :focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
        dialog { border: 0; padding: 0; background: #000; color: #fff; width: 100vw; height: 100dvh;
          max-width: none; max-height: none; }
        dialog[open] { display: flex; flex-direction: column; }
        dialog::backdrop { background: #000; }
        dialog .bar { display: flex; align-items: center; justify-content: space-between; gap: 12px;
          padding: max(12px, env(safe-area-inset-top)) 16px 12px; }
        dialog .bar button { color: #fff; background: rgba(255, 255, 255, .15); border: 0;
          border-radius: 16px; padding: 10px 18px; }
        dialog .stage { flex: 1; min-height: 0; display: flex; }
        dialog img, dialog video { width: 100%; height: 100%; object-fit: contain; }
      </style>
      <ha-card>
        <div class="filters" role="group" aria-label="Filter captures"></div>
        <div class="status" role="status">Loading captures…</div>
        <div class="grid"></div>
        <button class="more" hidden>Show more</button>
      </ha-card>
      <dialog><div class="bar"><span></span><button>Close</button></div><div class="stage"></div></dialog>`;
    const $ = (s) => this.shadowRoot.querySelector(s);
    this._el = { filters: $(".filters"), status: $(".status"), grid: $(".grid"), more: $(".more"),
      dialog: $("dialog"), caption: $(".bar span"), stage: $(".stage") };
    this._el.more.addEventListener("click", () => { this._limit += PAGE; this._render(); });
    $(".bar button").addEventListener("click", () => this._el.dialog.close());
    this._el.dialog.addEventListener("close", () => this._el.stage.replaceChildren());
  }

  _browse(id) {
    return this._hass.callWS({ type: "media_source/browse_media", media_content_id: id });
  }

  async _url(id) {
    if (!this._urls.has(id)) {
      const { url } = await this._hass.callWS({ type: "media_source/resolve_media", media_content_id: id });
      this._urls.set(id, this._hass.hassUrl ? this._hass.hassUrl(url) : url);
    }
    return this._urls.get(id);
  }

  async _load() {
    const run = (this._run = (this._run || 0) + 1);
    try {
      if (!this._cameraId) {
        const cameras = (await this._browse(ROOT)).children;
        const match = cameras.find((c) => c.title === this._config.camera) || cameras[0];
        if (!match) throw new Error("No camera found");
        this._cameraId = match.media_content_id;
      }
      const groups = (await this._browse(this._cameraId)).children;
      if (!groups.some((g) => g.media_content_id === this._group)) this._group = groups[0].media_content_id;
      const items = (await this._browse(this._group)).children;
      if (run !== this._run) return;
      this._groups = groups;
      this._items = items;
      this._render();
    } catch (err) {
      if (run !== this._run) return;
      this._version = undefined; // try again on the next update
      this._el.status.textContent = `Could not load captures: ${err.message || err.code || err}`;
    }
  }

  _render() {
    const { filters, status, grid, more } = this._el;
    filters.replaceChildren(...this._groups.map((g) => {
      const b = document.createElement("button");
      b.textContent = g.title;
      b.setAttribute("aria-pressed", String(g.media_content_id === this._group));
      b.addEventListener("click", () => {
        this._group = g.media_content_id;
        this._limit = PAGE;
        this._load();
      });
      return b;
    }));
    status.textContent = this._items.length ? "" : "No captures here yet.";
    const kept = new Map([...grid.children].map((n) => [n.dataset.id, n]));
    grid.replaceChildren(...this._items.slice(0, this._limit).map(
      (i) => kept.get(i.media_content_id) || this._tile(i)));
    more.hidden = this._items.length <= this._limit;
  }

  _tile(item) {
    const video = item.media_class === "video";
    const tile = document.createElement("button");
    tile.className = "item";
    tile.dataset.id = item.media_content_id;
    const thumb = document.createElement("span");
    thumb.className = "thumb";
    const title = document.createElement("span");
    title.className = "title";
    title.textContent = item.title;
    tile.append(thumb, title);
    tile.setAttribute("aria-label", `${video ? "Video" : "Photo"}, ${item.title}`);
    tile.addEventListener("click", () => this._open(item, video));
    this._url(item.media_content_id).then((url) => {
      const media = document.createElement(video ? "video" : "img");
      if (video) {
        media.muted = true;
        media.playsInline = true;
        media.preload = "metadata";
        media.src = `${url}#t=0.1`;
        const play = document.createElement("span");
        play.className = "play";
        play.textContent = "▶ Video";
        thumb.append(media, play);
      } else {
        media.loading = "lazy";
        media.alt = "";
        media.src = url;
        thumb.append(media);
      }
    }).catch(() => { title.textContent = `${item.title} (unavailable)`; });
    return tile;
  }

  async _open(item, video) {
    const { dialog, caption, stage } = this._el;
    let url;
    try {
      this._urls.delete(item.media_content_id); // links expire, so get a fresh one
      url = await this._url(item.media_content_id);
    } catch {
      return;
    }
    const media = document.createElement(video ? "video" : "img");
    if (video) {
      media.controls = true;
      media.autoplay = true;
      media.playsInline = true;
    } else {
      media.alt = item.title;
    }
    media.src = url;
    caption.textContent = item.title;
    stage.replaceChildren(media);
    dialog.showModal();
  }
}

customElements.define("gardepro-captures-card", GardeProCapturesCard);
window.customCards = window.customCards || [];
window.customCards.push({
  type: "gardepro-captures-card",
  name: "GardePro captures",
  description: "Browse trail camera photos and videos.",
});
