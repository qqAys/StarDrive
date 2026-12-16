// Only presentation state lives here. The server resolves every path against its page.
export default {
  props: { tableId: Number, labels: Object, batch: Boolean, revision: Number },
  emits: ["command"],
  template: `
    <div class="sd-controls">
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
  data: () => ({ target: null, sheet: false, cursor: null, anchorPath: null }),
  computed: {
    actions() {
      return [
        this.target.type === "dir"
          ? ["open", "folder_open"]
          : ["preview", "visibility"],
        ["download", "download"],
        ["share", "share"],
        ["rename", "edit"],
        ["move", "drive_file_move"],
        ["copy", "content_copy"],
        ["info", "info_outline"],
        ["delete", "delete_outline"],
      ];
    },
  },
  watch: {
    revision() {
      this.target = null;
      this.anchorPath = null;
      this.$nextTick(() =>
        this.mark(this.rows().find((r) => r.dataset.path === this.cursor)),
      );
    },
    batch() {
      this.mark(null);
    },
  },
  mounted() {
    this.listeners = new AbortController();
    const signal = this.listeners.signal;
    this.root = document.getElementById("c" + this.tableId);
    for (const type of [
      "click",
      "contextmenu",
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
    this.listeners.abort();
  },
  methods: {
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
      this.$emit("command", { action, path: row?.dataset.path, paths });
    },
    focusPath(path) {
      this.$nextTick(() =>
        this.mark(
          this.rows().find((r) => r.dataset.path === path),
          true,
        ),
      );
    },
    mark(row, focus = false) {
      this.cursor = row?.dataset.path || null;
      for (const entry of this.rows()) {
        const tr = entry.closest("tr");
        tr.tabIndex = entry === row ? 0 : -1;
        if (!this.batch) {
          tr.classList.toggle("selected", entry === row);
          tr.setAttribute("aria-selected", String(entry === row));
        } else tr.removeAttribute("aria-selected");
      }
      if (focus && row) {
        const tr = row.closest("tr");
        tr.focus({ preventScroll: true });
        tr.scrollIntoView({ block: "nearest" });
      }
    },
    click(e) {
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
        const rows = this.rows(),
          from = rows.findIndex((r) => r.dataset.path === this.anchorPath),
          to = rows.indexOf(row);
        if (e.shiftKey && from >= 0) {
          this.send(
            "range",
            row,
            rows
              .slice(Math.min(from, to), Math.max(from, to) + 1)
              .map((r) => r.dataset.path),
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
      this.mark(row, true);
      if (this.touch && row.dataset.type === "file") this.send("preview", row);
    },
    pointerdown(e) {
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
      this.$emit("command", { action, path: this.target.path });
      this.$refs.popup.hide();
    },
    keydown(e) {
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
      const row = rows[index] || rows[0];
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
      else if (!row) return;
      else if (["ArrowDown", "ArrowUp"].includes(e.code)) {
        const next = rows[index + (e.code === "ArrowDown" ? 1 : -1)];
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
