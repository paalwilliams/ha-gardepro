/* Tile that opens a trail camera's settings in a dialog.
 *
 * Everything visible is a Home Assistant element (tile card, dialog, entity rows), so the card
 * follows the active theme and behaves like the rest of the dashboard.
 *
 * type: custom:trail-camera-settings-card
 * title: Camera settings          # optional
 * icon: mdi:tune                  # optional
 * entities:                       # entity IDs, or entity row options plus an optional group
 *   - entity: select.<camera>_capture_type
 *     name: Capture type
 *     icon: mdi:camera
 *     group: Capture
 */
class TrailCameraSettingsCard extends HTMLElement {
  setConfig(config) {
    if (!Array.isArray(config?.entities) || !config.entities.length) {
      throw new Error("Please define at least one entity");
    }
    this._config = {
      title: "Camera settings",
      icon: "mdi:tune",
      ...config,
      entities: config.entities.map((item) => (typeof item === "string" ? { entity: item } : item)),
    };
    this._build();
  }

  set hass(hass) {
    this._hass = hass;
    if (this._tile) this._tile.hass = hass;
    if (this._dialog?.open) this._updateRows();
  }

  getCardSize() {
    return 1;
  }

  getGridOptions() {
    return { columns: 12, rows: 1, min_columns: 6, min_rows: 1 };
  }

  async _build() {
    const config = this._config;
    const helpers = await window.loadCardHelpers();
    if (config !== this._config) return; // replaced while loading

    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    const style = document.createElement("style");
    style.textContent = `
      :host { display: block; height: 100%; }
      .rows { display: flex; flex-direction: column; gap: var(--ha-space-2, 8px); }
      .rows > :first-child::part(divider) { display: none; }
      .rows > :first-child::part(label) { margin-top: 0; }
    `;

    this._tile = helpers.createCardElement({
      type: "tile",
      entity: config.entities[0].entity,
      name: config.title,
      icon: config.icon,
      hide_state: true,
      tap_action: { action: "fire-dom-event" },
      icon_tap_action: { action: "fire-dom-event" },
    });
    this._tile.addEventListener("ll-custom", (ev) => {
      ev.stopPropagation();
      this._updateRows();
      this._dialog.open = true;
    });

    const rows = document.createElement("div");
    rows.className = "rows";
    this._rows = this._rowConfigs(config.entities).map((row) => helpers.createRowElement(row));
    rows.append(...this._rows);

    this._dialog = document.createElement("ha-dialog");
    this._dialog.headerTitle = config.title;
    this._dialog.addEventListener("closed", (ev) => {
      if (ev.target === this._dialog) this._dialog.open = false;
    });
    this._dialog.append(rows);

    this.shadowRoot.replaceChildren(style, this._tile, this._dialog);
    if (this._hass) this.hass = this._hass;
  }

  /* Entity rows in order of first appearance of their group, each group under a section label. */
  _rowConfigs(entities) {
    const groups = new Map();
    for (const { group = "", ...row } of entities) {
      if (!groups.has(group)) groups.set(group, []);
      groups.get(group).push(row);
    }
    return [...groups].flatMap(([label, rows]) =>
      label ? [{ type: "section", label }, ...rows] : rows
    );
  }

  _updateRows() {
    for (const row of this._rows) row.hass = this._hass;
  }
}

if (!customElements.get("trail-camera-settings-card")) {
  customElements.define("trail-camera-settings-card", TrailCameraSettingsCard);
}
window.customCards = window.customCards || [];
window.customCards.push({
  type: "trail-camera-settings-card",
  name: "Trail Camera settings",
  description: "Tile that opens a trail camera's settings.",
});
