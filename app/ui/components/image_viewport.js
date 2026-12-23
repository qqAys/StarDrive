// Quasar owns gesture tracking and cleanup. Keep the browser's native scroll bounds.
export default {
  props: { scale: Number },
  template: `
    <div v-touch-pan.mouse.prevent="scale > 1 ? pan : null" @dragstart.prevent
         @load.capture="measure" :style="{'--scale':scale}"
         :class="{'sd-zoomed':scale > 1}">
      <slot />
    </div>
  `,
  watch: {
    scale() {
      // Keep the point at the center of the viewport in view while zooming.
      const pane = this.$el;
      const x = (pane.scrollLeft + pane.clientWidth / 2) / pane.scrollWidth;
      const y = (pane.scrollTop + pane.clientHeight / 2) / pane.scrollHeight;
      this.$nextTick(() => pane.scrollTo(
        x * pane.scrollWidth - pane.clientWidth / 2, y * pane.scrollHeight - pane.clientHeight / 2,
      ));
    },
  },
  methods: {
    measure({ target }) {
      if (target.naturalHeight && target.naturalWidth)
        this.$el.style.setProperty("--ratio", target.naturalWidth / target.naturalHeight);
    },
    pan({ delta }) {
      this.$el.scrollBy(-delta.x, -delta.y);
    },
  },
};
