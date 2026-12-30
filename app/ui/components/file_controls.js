// Only presentation state lives here. The server resolves every path against its page.
export default {
  props: {
    grid: Boolean,
    folders: Array,
    loadingFolder: String,
    current: String,
    quota: String,
    usage: String,
    ratio: Number,
    measuring: Boolean,
    tableId: Number,
    labels: Object,
    batch: Boolean,
    revision: Number,
  },
  emits: ["command", "navigate", "thumbnail", "tree"],
  template: `
    <div class="sd-controls" :class="{'sd-grid-state':grid,'sd-batch-state':batch}">
      <component :is="mobile?'q-dialog':'aside'" v-if="mobile || expanded"
        :style="mobile ? null : {'--tree-depth':treeDepth}"
        position="left" :model-value="expanded" @update:model-value="setExpanded">
        <div role="navigation" class="sd-sidebar" :aria-label="labels.files">
          <div class="sd-sidebar-top">
            <q-btn flat align="left" icon="search" :label="labels.search" @click="navigate('search')" />
            <q-btn v-if="mobile" icon="close" round flat :aria-label="labels.close" @click="setExpanded(false)" />
          </div>
          <q-btn flat align="left" icon="link" :label="labels.shares" @click="navigate('shares')" />
          <q-btn flat align="left" icon="drive_folder_upload" :label="labels.uploads" @click="navigate('uploads')" />
          <div class="sd-sidebar-scroll">
            <div class="sd-folder-tree">
              <template v-for="node in folders" :key="node.path">
                <div class="sd-folder" :style="{'--depth':node.depth}" :data-path="node.path">
                  <q-btn flat dense class="sd-branch" :disable="node.leaf || loadingFolder != null"
                    :loading="loadingFolder===node.path" :aria-expanded="node.leaf?null:node.expanded"
                    :class="{'invisible':node.leaf}"
                    :aria-label="(node.expanded?labels.collapse:labels.expand)+' '+(node.name || labels.files)"
                    :icon="node.expanded?'expand_more':'chevron_right'"
                    @click="$emit('tree', {action:'toggle', path:node.path})" />
                  <q-btn flat align="left" class="sd-folder-link" :icon="node.expanded?'folder_open':'folder'"
                    :aria-current="current===node.path?'page':null" :title="node.name?node.path:labels.files"
                    @click="openFolder(node.path)">
                    <span dir="auto">{{node.name || labels.files}}</span>
                  </q-btn>
                  <q-btn v-if="node.more" dense flat class="sd-more-folders" icon="more_horiz"
                    :disable="loadingFolder != null" :aria-label="labels.more" :title="labels.more"
                    @click="$emit('tree',{action:'more', path:node.path})" />
                </div>
              </template>
            </div>
          </div>
          <section>
            <strong><q-icon name="storage" />{{labels.storage}}</strong>
            <div>{{labels.quota}} <b>{{quota}}</b></div>
            <q-linear-progress v-if="ratio!=null" :value="ratio" rounded />
            <div v-if="usage" role="status">{{labels.used}} <b>{{usage}}</b></div>
            <q-btn flat :loading="measuring" icon="data_usage"
              :label="measuring?labels.measuring:labels.calculate" @click="navigate('usage')" />
          </section>
        </div>
      </component>
      <span ref="anchor" class="sd-menu-anchor"></span>
      <component :is="sheet ? 'q-dialog' : 'q-menu'" v-if="target"
          ref="popup" :target="sheet ? undefined : $refs.anchor" no-parent-event :transition-duration="0"
          :position="sheet ? 'bottom' : undefined" anchor="bottom left" self="top left"
          @hide="target=null" @show="$refs.list.$el.querySelector('button')?.focus()">
        <q-list ref="list" class="sd-command-list" @keydown="menuKey">
          <div class="sd-command-title" dir="auto">{{ target.name }}</div>
          <q-item v-for="[id, icon] in actions" :key="id" clickable tag="button"
                  @click="execute(id)" :class="{'sd-danger':id==='delete'}">
            <q-item-section avatar><q-icon :name="icon" /></q-item-section>
            <q-item-section>{{ labels[id] }}</q-item-section>
          </q-item>
        </q-list>
      </component>
    </div>`,
  data: () => ({
    mobile: false,
    expanded: true,
    target: null,
    sheet: false,
    cursor: null,
    anchorPath: null,
  }),
  computed: {
    treeDepth() {
      return this.folders.reduce((max, node) => Math.max(max, node.depth), 0);
    },
    actions() {
      return [
        this.target.type === "dir"
          ? ["open", "folder_open"]
          : ["preview", "visibility"],
        ["download", "download"],
        ["share", "share"],
        ...(this.target.type === "dir" ? [["collect", "drive_folder_upload"]] : []),
        ["rename", "edit"],
        ["move", "drive_file_move"],
        ["copy", "content_copy"],
        ["info", "info_outline"],
        ["delete", "delete_outline"],
      ];
    },
  },
  watch: {
    current() {
      this.$nextTick(this.revealFolder);
    },
    grid() {
      this.$nextTick(() => {
        this.observeImages(false);
        if (this.cursor) this.focusPath(this.cursor);
      });
    },
    revision() {
      this.pointerup();
      this.target = null;
      this.$nextTick(() => {
        this.root.querySelector(".q-table__middle")?.scrollTo(0, 0);
        this.observeImages(true);
      });
      this.anchorPath = null;
      this.$nextTick(() =>
        this.mark(this.rows().find((r) => r.dataset.path === this.cursor)),
      );
    },
    batch() {
      this.$nextTick(() => {
        this.mark(null);
        this.observeImages(false);
      });
    },
  },
  mounted() {
    this.listeners = new AbortController();
    const signal = this.listeners.signal;
    this.root = document.getElementById("c" + this.tableId);
    this.breakpoint = matchMedia("(max-width: 940px)");
    this.breakpoint.addEventListener("change", this.layout, { signal });
    this.layout();
    this.images = new Map();
    this.observer = new IntersectionObserver((entries) => {
      for (const entry of entries)
        if (entry.isIntersecting && this.grid) {
          this.observer.unobserve(entry.target);
          const path = entry.target.closest(".sd-entry")?.dataset.path;
          if (path) this.$emit("thumbnail", { revision: this.revision, path });
        }
    });
    window.visualViewport?.addEventListener("resize", this.viewport, {
      signal,
    });
    this.viewport();
    this.$nextTick(this.syncButtons);
    for (const type of [
      "click",
      "contextmenu",
      "focusin",
      "pointerdown",
      "pointermove",
      "pointerup",
      "pointercancel",
    ])
      this.root.addEventListener(type, this[type], { signal, capture: true });
    document.addEventListener("keydown", this.keydown, { signal });
  },
  beforeUnmount() {
    clearTimeout(this.timer);
    cancelAnimationFrame(this.focusFrame);
    this.listeners.abort();
    this.observer.disconnect();
    this.images.clear();
    document.documentElement.style.removeProperty("--sd-viewport");
  },
  methods: {
    viewport() {
      const view = window.visualViewport;
      if (view && view.scale === 1)
        document.documentElement.style.setProperty(
          "--sd-viewport",
          view.height + "px",
        );
    },
    layout() {
      this.mobile = this.breakpoint.matches;
      this.setExpanded(!this.mobile);
      this.target = null;
      this.pointerup();
    },
    setExpanded(value) {
      this.expanded = value;
      if (value) this.$nextTick(this.revealFolder);
      this.syncButtons();
    },
    syncButtons() {
      this.root
        .querySelector(".sd-nav-toggle")
        ?.setAttribute("aria-expanded", String(this.expanded));
      const button = this.root.querySelector(".sd-view-toggle");
      if (!button) return;
      button.setAttribute(
        "aria-label",
        this.grid ? this.labels.list : this.labels.grid,
      );
      button.title = this.grid ? this.labels.list : this.labels.grid;
      const icon = button.querySelector("i");
      if (icon) icon.textContent = this.grid ? "view_list" : "grid_view";
    },
    openFolder(path) {
      if (this.mobile) this.setExpanded(false);
      this.$emit("tree", { action: "open", path });
    },
    revealFolder() {
      const active = document.querySelector(".sd-folder [aria-current]");
      const pane = active?.closest(".sd-sidebar-scroll");
      if (!pane) return;
      const bounds = pane.getBoundingClientRect();
      const row = active.closest(".sd-folder").getBoundingClientRect();
      const offset = row.top - bounds.top;
      // Keep the branch toggle and label visible without scrolling the workspace.
      if (row.left < bounds.left) pane.scrollLeft += row.left - bounds.left;
      else if (row.right > bounds.left + pane.clientWidth)
        pane.scrollLeft += row.right - bounds.left - pane.clientWidth;
      if (offset < 0 || offset + active.offsetHeight > pane.clientHeight)
        pane.scrollTop += offset - pane.clientHeight / 2;
    },
    navigate(value) {
      if (this.mobile && value !== "usage") this.setExpanded(false);
      this.$emit("navigate", value);
    },
    observeImages(reset) {
      this.observer.disconnect();
      if (reset) this.images.clear();
      this.syncButtons();
      for (const row of this.rows()) {
        const img = row.querySelector("img.sd-thumb");
        if (!img) continue;
        const src = this.images.get(row.dataset.path);
        if (src) img.src = src;
        else {
          img.removeAttribute("src");
          if (this.grid) this.observer.observe(row);
        }
      }
    },
    showThumbnail(revision, path, src) {
      if (revision !== this.revision) return;
      this.images.set(path, src);
      const img = this.rows()
        .find((row) => row.dataset.path === path)
        ?.querySelector("img.sd-thumb");
      if (img) img.src = src;
    },
    rows() {
      return Array.from(
        this.root.querySelectorAll("tbody .sd-entry[data-path]"),
      );
    },
    entry(e) {
      return e.target
        .closest("tbody tr")
        ?.querySelector(".sd-entry[data-path]");
    },
    send(action, row, paths) {
      this.$emit("command", {
        action,
        revision: this.revision,
        path: row?.dataset.path,
        paths,
      });
    },
    table() {
      return getElement(this.tableId).$refs.qRef;
    },
    pagePaths() {
      return this.table().rows.map((row) => row.path);
    },
    focusin(e) {
      // A closing page-size popup can restore focus after a row was clicked.
      // Respect explicit Tab and pointer navigation back into the selector.
      const row = e.relatedTarget?.closest("tbody tr");
      if (
        this.rowFocus &&
        row &&
        this.root.contains(row) &&
        e.target.closest(".q-table__select") &&
        document.querySelector('[id^="q-portal--menu--"]')
      ) {
        row.focus({ preventScroll: true });
      }
    },
    focusPath(path, takeFocus = true) {
      cancelAnimationFrame(this.focusFrame);
      const rev = this.revision;
      const focus = (attempt) => {
        if (rev !== this.revision || this.listeners.signal.aborted) return;
        const row = this.rows().find((r) => r.dataset.path === path);
        const select = () => {
          if (!row.isConnected || this.revision !== rev) return;
          this.mark(row, takeFocus);
          // Keep keyboard focus inside the preview while revealing its row.
          if (!takeFocus) row.closest("tr").scrollIntoView({ block: "nearest" });
        };
        if (row) {
          if (!attempt) return select();
          this.focusFrame = requestAnimationFrame(select);
          return;
        }
        const index = this.pagePaths().indexOf(path);
        if (index < 0 || attempt > 16) return;
        if (!attempt) {
          // Quasar refocuses the slice container when a focused row is recycled.
          // Move focus before the slice changes so it cannot steal the new row.
          const body = document.activeElement?.closest("tbody");
          if (takeFocus && body && this.root.contains(body)) {
            body.tabIndex = -1;
            body.focus({ preventScroll: true });
          }
          this.table().scrollTo(index);
        }
        this.focusFrame = requestAnimationFrame(() => focus(attempt + 1));
      };
      this.$nextTick(() => focus(0));
    },
    mark(row, focus = false, scroll = true) {
      this.cursor = row?.dataset.path || null;
      for (const entry of this.rows()) {
        const tr = entry.closest("tr");
        tr.tabIndex = entry === row ? 0 : -1;
        if (!this.batch) {
          tr.setAttribute("aria-selected", String(entry === row));
        } else tr.removeAttribute("aria-selected");
      }
      if (focus && row) {
        const tr = row.closest("tr");
        this.rowFocus = true;
        tr.focus({ preventScroll: true });
        if (scroll) tr.scrollIntoView({ block: "nearest" });
      }
    },
    click(e) {
      if (e.target.closest(".sd-nav-toggle"))
        return this.setExpanded(!this.expanded);
      if (!this.batch && e.target.closest(".sd-title")) {
        // Clicking the static title moves focus to the NiceGUI layout.
        this.root
          .querySelector('tbody tr[aria-selected="true"]')
          ?.focus({ preventScroll: true });
        return;
      }
      if (e.target.closest(".sd-view-toggle")) {
        this.send("view");
        return;
      }
      const row = this.entry(e);
      if (!row) return;
      if (this.suppressUntil > performance.now()) {
        e.preventDefault();
        e.stopPropagation();
        return;
      }
      if (e.target.closest(".sd-more")) return this.menu(e, row);
      if (e.target.closest(".q-checkbox")) {
        this.anchorPath = row.dataset.path;
        return;
      }
      if (e.shiftKey || e.ctrlKey || e.metaKey) {
        e.preventDefault();
        e.stopPropagation();
        const rows = this.pagePaths(),
          from = rows.indexOf(this.anchorPath),
          to = rows.indexOf(row.dataset.path);
        if (e.shiftKey && from >= 0) {
          this.send(
            "range",
            row,
            rows.slice(Math.min(from, to), Math.max(from, to) + 1),
          );
        } else {
          this.send(
            "toggle",
            row,
            this.batch || !this.cursor ? [] : [this.cursor],
          );
          this.anchorPath = row.dataset.path;
        }
        return;
      }
      if (e.target.closest("button")) return;
      this.anchorPath = row.dataset.path;
      if (this.batch) return this.send("toggle", row);
      this.mark(row, true, false);
      if (this.touch)
        this.send(row.dataset.type === "file" ? "preview" : "open", row);
    },
    pointerdown(e) {
      this.rowFocus = false;
      this.pointerup();
      if (!e.isPrimary) return;
      this.touch = e.pointerType === "touch";
      this.suppressUntil = 0;
      const row = this.entry(e);
      if (!this.touch || !row || e.target.closest(".sd-more,.q-checkbox"))
        return;
      this.start = [e.clientX, e.clientY];
      this.timer = setTimeout(() => {
        this.suppressUntil = performance.now() + 1000;
        this.anchorPath = row.dataset.path;
        this.send("toggle", row);
      }, 500);
    },
    pointermove(e) {
      if (
        this.start &&
        Math.hypot(e.clientX - this.start[0], e.clientY - this.start[1]) > 9
      )
        clearTimeout(this.timer);
    },
    pointerup() {
      clearTimeout(this.timer);
      this.start = null;
    },
    pointercancel() {
      this.pointerup();
    },
    contextmenu(e) {
      const row = this.entry(e);
      if (!row || e.shiftKey) return;
      e.preventDefault();
      if (!this.batch && !this.touch) this.menu(e, row);
    },
    menu(e, row) {
      this.mark(row);
      this.sheet = matchMedia("(max-width:740px), (pointer:coarse)").matches;
      this.target = { ...row.dataset };
      const box = e.target.closest("button")?.getBoundingClientRect();
      Object.assign(this.$refs.anchor.style, {
        left: (box?.left ?? e.clientX) + "px",
        top: (box?.bottom ?? e.clientY) + "px",
      });
      this.$nextTick(() => this.$refs.popup?.show());
    },
    menuKey(e) {
      if (!["ArrowUp", "ArrowDown"].includes(e.code)) return;
      e.preventDefault();
      const choices = Array.from(e.currentTarget.querySelectorAll("button"));
      choices[
        (choices.indexOf(document.activeElement) +
          (e.code === "ArrowUp" ? -1 : 1) +
          choices.length) %
          choices.length
      ].focus();
    },
    execute(action) {
      this.$emit("command", {
        action,
        revision: this.revision,
        path: this.target.path,
      });
      this.$refs.popup.hide();
    },
    keydown(e) {
      if (e.code === "Tab") this.rowFocus = false;
      if (
        e.defaultPrevented ||
        e.isComposing ||
        e.keyCode === 229 ||
        e.altKey ||
        e.shiftKey ||
        this.root.inert ||
        this.target ||
        document.querySelector(
          ".q-menu:not([class*=leave-active]),.q-dialog--modal:not([class*=leave-active])",
        ) ||
        (e.target !== document.body && !this.root.contains(e.target)) ||
        e.target.closest(
          "input,textarea,select,video,audio,iframe,[contenteditable]",
        )
      )
        return;
      if (
        e.target.closest("button,a,[role=button],[role=checkbox]") &&
        !(e.code === "Escape" && this.batch)
      )
        return;
      const mod = e.ctrlKey || e.metaKey;
      const rows = this.rows();
      const index = rows.findIndex((r) => r.dataset.path === this.cursor);
      const row = rows[index] || (this.cursor ? null : rows[0]);
      if (mod && e.code === "KeyK")
        this.root.querySelector(".sd-name-filter input")?.focus();
      else if (mod && e.code === "KeyA" && rows.length) this.send("all");
      else if (mod) return;
      else if (e.code === "Escape" && this.batch) this.send("done");
      else if (this.batch) return;
      else if (e.code === "Slash")
        this.root.querySelector(".sd-name-filter input")?.focus();
      else if (
        e.code === "Backspace" &&
        this.root.querySelector(".sd-path button")
      )
        this.send("back");
      else if (
        !this.grid &&
        ["ArrowDown", "ArrowUp", "Home", "End"].includes(e.code)
      ) {
        const paths = this.pagePaths();
        const current = paths.indexOf(this.cursor);
        const next =
          paths[
            e.code === "Home"
              ? 0
              : e.code === "End"
                ? paths.length - 1
                : current < 0
                  ? 0
                  : current + (e.code === "ArrowDown" ? 1 : -1)
          ];
        if (!next) return;
        this.anchorPath = this.cursor = next;
        this.focusPath(next);
      } else if (!row) return;
      else if (
        ["ArrowDown", "ArrowUp"].includes(e.code) ||
        (this.grid && ["ArrowLeft", "ArrowRight"].includes(e.code))
      ) {
        const columns = this.grid
          ? getComputedStyle(row.closest("tbody")).gridTemplateColumns.split(
              " ",
            ).length
          : 1;
        const delta = {
          ArrowDown: columns,
          ArrowUp: -columns,
          ArrowLeft: -1,
          ArrowRight: 1,
        };
        const next = rows[index < 0 ? 0 : index + delta[e.code]];
        if (!next) return;
        this.mark(next, true);
        this.anchorPath = this.cursor;
      } else if (e.code === "Enter") this.send("open", row);
      else if (e.code === "Space" && row.dataset.type === "file")
        this.send("preview", row);
      else if (e.code === "F2") this.send("rename", row);
      else if (e.code === "Escape" && this.cursor) this.mark(null);
      else return;
      e.preventDefault();
    },
  },
};
