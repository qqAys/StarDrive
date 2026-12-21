// NiceGUI's global keyboard forwards every key, including native player controls.
// Keep the listener local to an open preview and detach it on teardown.
export default {
  template: "<span hidden></span>",
  props: { ignore: Array, dialogId: Number, navigate: Boolean, image: Boolean },
  emits: ["key"],
  mounted() {
    document.addEventListener("keydown", this.keydown);
  },
  beforeUnmount() {
    document.removeEventListener("keydown", this.keydown);
  },
  methods: {
    keydown(e) {
      if (
        e.defaultPrevented ||
        e.isComposing ||
        e.repeat ||
        e.ctrlKey ||
        e.metaKey ||
        e.altKey ||
        e.shiftKey ||
        document.fullscreenElement ||
        e.target.closest(
          "[contenteditable],input,textarea,select,audio,video,iframe",
        ) ||
        (!["Escape", "ArrowUp", "ArrowDown"].includes(e.key) &&
          this.ignore.includes(e.target.tagName.toLowerCase())) ||
        document.querySelector(".q-menu")
      )
        return;
      const card = document.querySelector(
        '[data-preview-id="' + this.dialogId + '"]',
      );
      if (
        !card ||
        (e.target !== document.body &&
          !card.closest(".q-dialog")?.contains(e.target))
      )
        return;
      if (
        e.key !== "Escape" &&
        !(this.navigate && card.classList.contains("sd-preview") &&
          (["ArrowUp", "ArrowDown"].includes(e.key) ||
            (this.image && ["ArrowLeft", "ArrowRight"].includes(e.key))))
      )
        return;
      e.preventDefault();
      this.$emit("key", {
        action: "keydown",
        key: e.key,
        code: e.code,
        location: e.location,
        repeat: false,
        ctrlKey: false,
        metaKey: false,
        shiftKey: false,
        altKey: false,
      });
    },
  },
};
