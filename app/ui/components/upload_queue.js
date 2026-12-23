// Keep File objects in the browser.
async function readEntry(entry, prefix, append, stopped) {
  const path = prefix + entry.name;
  if (entry.isFile) {
    const file = await new Promise((resolve, reject) => entry.file(resolve, reject));
    append(path, file);
    return;
  }
  const reader = entry.createReader();
  let empty = true;
  while (!stopped()) {
    // Chromium returns large directories in multiple batches.
    const children = await new Promise((resolve, reject) => reader.readEntries(resolve, reject));
    if (!children.length) break;
    empty = false;
    for (const child of children) {
      if (stopped()) return;
      await readEntry(child, path + "/", append, stopped);
    }
  }
  if (empty) append(path, null);
}

function bytes(value) {
  const unit = Math.min(4, Math.floor(Math.log2(Math.max(value, 1)) / 10));
  return (value / 1024 ** unit).toLocaleString(undefined, { maximumFractionDigits: 1 })
    + " " + ["B", "KiB", "MiB", "GiB", "TiB"][unit];
}

export default {
  props: { invited: Boolean, labels: Object, concurrency: Number, checkBytes: Number, directMin: Number, partTimeout: Number },
  emits: ["finished","closed"],
  template: `
    <div class="sd-transfer">
    <teleport v-if="minimized" to="body">
    <q-btn @click="restore" no-caps unelevated class="sd-transfer-toggle" icon="cloud_upload">
      <span role="status" class="sd-transfer-summary">
        <span>{{ labels.transfers }} {{ counts.saved || 0 }}/{{ items.length }}</span>
        <small>{{ transferStatus }}</small>
      </span>
      <q-linear-progress v-if="running" :value="progress" class="absolute-bottom" />
    </q-btn>
    </teleport>
    <q-dialog v-model="visible" @hide="hidden" :persistent="busy || items.length > 0" :aria-label="labels.title">
      <q-card class="sd-upload" @dragover.prevent @drop.prevent="drop">
        <header>
          <div class="row items-center justify-between no-wrap">
            <strong>{{ labels.title }}</strong>
            <div class="row no-wrap">
              <q-btn v-if="items.length || busy" flat round icon="minimize" :aria-label="labels.minimize" @click="minimize" />
              <q-btn flat round icon="close" :aria-label="labels.close" :disable="busy" @click="close" />
            </div>
          </div>
          <div class="sd-upload-path"><q-icon name="folder_open" size="18px" />
            <span>{{ labels.to }}</span> <bdi>{{ labels.home }}{{ directory === "." ? "" : " / " + directory }}</bdi></div>
          <small>{{ labels.stay }}</small>
        </header>
        <section v-if="!busy" class="sd-upload-drop" :class="{compact: items.length}">
          <input ref="files" type="file" multiple hidden @change="choose($event, false)">
          <input ref="folder" type="file" webkitdirectory multiple hidden @change="choose($event, true)">
          <template v-if="!items.length">
            <q-icon name="cloud_upload" size="42px" color="primary" />
            <b>{{ labels.drop }}</b>
          </template>
          <q-toggle v-if="!invited" v-model="ignoreHidden" dense :disable="started" :label="labels.ignoreHidden" />
          <div class="sd-upload-buttons">
            <q-btn outline no-caps color="primary" icon="note_add" :label="labels.files" @click="$refs.files.click()" />
            <q-btn v-if="folderSupported" outline no-caps color="primary" icon="drive_folder_upload"
                   :label="labels.folder" @click="$refs.folder.click()" />
          </div>
          <small v-if="!items.length">{{ folderSupported ? labels.hint : labels.unsupported }}</small>
        </section>
        <div v-if="reading" role="status"><q-spinner /> {{ labels.reading }} {{ items.length }}</div>
        <small v-if="warning || ignored" role="alert" :class="warning ? 'sd-upload-warning' : 'sd-muted'">
          {{ warning }} <span v-if="ignored">{{ labels.ignored }} {{ ignored }}</span>
        </small>
        <template v-if="items.length">
          <div class="sd-upload-summary">
            <div class="row items-center justify-between">
              <b>{{ labels.count }} {{ items.length }}</b>
              <span>{{ busy ? bytes(sent) + " / " : "" }}{{ bytes(total) }}</span>
            </div>
            <q-linear-progress v-if="running" rounded size="7px" :value="progress" />
            <small v-if="!started">{{ labels.policy }}</small>
            <div v-else class="sd-upload-results" role="status">
              <span v-for="state in ['saved','exists','cancelled']" :key="state"
                    v-show="counts[state]" :class="state">{{ labels[state] }} {{ counts[state] }}</span>
              <q-btn v-if="counts.failed" dense no-caps rounded :outline="!failedOnly"
                     color="negative" :aria-pressed="failedOnly" icon="filter_list"
                     :label="labels.failed + ' ' + counts.failed" @click="failedOnly = !failedOnly" />
              <q-btn v-if="failedOnly" flat dense no-caps color="primary" :label="labels.all"
                     @click="failedOnly = false" />
            </div>
            <small v-if="active" class="sd-current">
              <span class="ellipsis" dir="auto" :title="active.path">{{ active.path }}</span>
              <span>{{ labels[active.state] }} {{ percent(active) }}%</span>
              <span v-if="inFlight.length > 1">+{{ inFlight.length - 1 }}</span>
            </small>
          </div>
          <q-virtual-scroll :key="failedOnly" :items="visibleItems" :virtual-scroll-item-size="60" class="sd-upload-list"
                            v-slot="{ item }">
            <div class="sd-upload-item" :key="item.path">
              <q-icon :name="item.file ? 'description' : 'folder'" size="22px" />
              <div class="col">
                <div dir="auto" class="sd-upload-name">{{ item.path }}</div>
                <small class="sd-upload-detail">
                  <span v-if="item.file">{{ bytes(item.file.size) }}</span>
                  <span :class="item.state">{{ item.error || labels[item.state] }}
                    <span v-if="inFlight.includes(item)">{{ percent(item) }}%</span>
                  </span>
                </small>
              </div>
              <q-icon v-if="item.state === 'saved'" name="check_circle" color="positive" size="20px" />
              <q-btn v-else-if="!busy" flat round icon="close" :aria-label="labels.remove + ' ' + item.path"
                     @click="remove(item)" />
            </div>
          </q-virtual-scroll>
        </template>
        <footer v-if="busy || candidates.length" class="sd-upload-buttons">
          <q-btn v-if="busy" outline no-caps color="negative" icon="stop" :label="labels.stop" @click="confirmation = 'stop'" />
          <template v-else>
            <q-btn flat no-caps :label="labels.clear" @click="clear" />
            <q-btn v-if="counts.exists && !invited" outline no-caps color="negative" :label="labels.replace" @click="confirmation = 'replace'" />
            <q-btn v-if="counts.queued || counts.failed || counts.cancelled" unelevated no-caps color="primary"
                   icon="upload" :label="counts.queued ? labels.start : labels.retry" @click="run(false)" />
            <q-btn v-else-if="items.length" color="primary" no-caps :label="labels.done" @click="close" />
          </template>
        </footer>
        <q-dialog :model-value="!!confirmation" @hide="confirmation = null">
          <q-card class="sd-upload-confirm">
            <q-card-section>{{ confirmation === 'stop' ? labels.confirmStop : labels.confirmReplace }}</q-card-section>
            <q-card-actions align="right">
              <q-btn flat no-caps autofocus :label="labels.cancel" @click="confirmation = null" />
              <q-btn unelevated no-caps color="negative" :label="labels.confirm" @click="confirm" />
            </q-card-actions>
          </q-card>
        </q-dialog>
      </q-card>
    </q-dialog>
    </div>
  `,
  data() {
    return {
      failedOnly: false, minimized: false, visible: false, directory: ".", destination: "",
      candidates: [], duplicates: 0, ignoreHidden: true, warning: "",
      reading: false, running: false, stopped: false, started: false,
      confirmation: null, inFlight: [], requests: new Set(), direct: false,
      batchCounts: null, batchSaved: 0,
      folderSupported: "webkitdirectory" in document.createElement("input"),
    };
  },
  computed: {
    active() { return this.inFlight[0]; },
    items() {
      return this.ignoreHidden ? this.candidates.filter(item => !item.hidden) : this.candidates;
    },
    visibleItems() {
      return this.failedOnly ? this.items.filter(item => item.state === "failed") : this.items;
    },
    ignored() { return this.duplicates + this.candidates.length - this.items.length; },
    transferStatus() {
      if (this.reading) return this.labels.reading;
      if (this.active) return this.labels[this.active.state];
      for (const state of ["failed", "cancelled", "exists", "queued"])
        if (this.counts[state]) return this.labels[state];
      return this.labels.saved;
    },
    busy() { return this.reading || this.running; },
    counts() {
      if (this.batchCounts) return this.batchCounts;
      const counts = {};
      for (const item of this.items) counts[item.state] = (counts[item.state] || 0) + 1;
      return counts;
    },
    total() { return this.items.reduce((sum, item) => sum + (item.file?.size || 0), 0); },
    savedBytes() {
      if (this.batchCounts) return this.batchSaved;
      return this.items.reduce((sum, item) => sum + (item.state === "saved" ? item.file?.size || 0 : 0), 0);
    },
    sent() { return this.inFlight.reduce((sum, item) => sum + item.loaded, this.savedBytes); },
    progress() {
      return this.total ? this.sent / this.total : (this.counts.saved || 0) / this.items.length;
    },
  },
  mounted() {
    window.addEventListener("beforeunload", this.leaving);
  },
  beforeUnmount() {
    window.removeEventListener("beforeunload",this.leaving);
    this.stopped = true;
    this.cancelRequests();
  },
  methods: {
    bytes,
    percent(item) { return item.file?.size ? Math.floor(item.loaded * 100 / item.file.size) : 100; },
    cancelRequests() {
      for (const request of this.requests) request.abort();
    },
    leaving(event) {
      if (this.busy || this.items.some(item=>item.state!=="saved")) {
        event.preventDefault();
        event.returnValue = true;
      }
    },
    minimize() { this.minimized=true; this.visible=false; },
    restore() { this.minimized=false; this.visible=true; },
    hidden() {
      if (!this.visible && !this.minimized && !this.busy) {
        this.clear();
        this.$emit("closed",this.destination);
        this.destination="";
      }
    },
    merging(token) {
      const item = this.inFlight.find(entry => entry.commitToken === token);
      if (item) item.state = "merging";
    },
    open(key, directory, direct) {
      this.minimized=false;
      this.direct = direct;
      this.directory = directory;
      this.destination = key;
      this.ignoreHidden = true;
      this.clear();
      this.visible = true;
    },
    clear() {
      this.failedOnly = false;
      this.candidates = [];
      this.duplicates = 0;
      this.started = false;
      this.warning = "";
    },
    close() {
      this.clear();
      this.visible = false;
    },
    remove(item) {
      const index = this.candidates.indexOf(item);
      if (index < 0) return;
      this.candidates.splice(index, 1);
      if (!this.counts.failed) this.failedOnly = false;
      if (!this.candidates.length) this.clear();
    },
    collector() {
      this.failedOnly = false;
      const paths = new Set(this.candidates.map(item => item.path));
      this.warning = "";
      return (path, file) => {
        if (paths.has(path)) {
          this.duplicates++;
          return;
        }
        paths.add(path);
        const hidden = path.split("/").some(part => part.startsWith("."));
        this.candidates.push({ path, file, hidden, state: "queued", error: "" });
      };
    },
    choose(event, folder) {
      const append = this.collector();
      const files = event.target.files;
      if (!files.length) this.warning = this.labels.empty;
      for (const file of files) {
        if (folder && !file.webkitRelativePath) this.warning = this.labels.unreadable;
        else append(folder ? file.webkitRelativePath : file.name, file);
      }
      event.target.value = "";
    },
    async drop(event) {
      if (this.busy) return;
      const append = this.collector();
      // Read all handles before the drag data store becomes unavailable.
      const entries = Array.from(event.dataTransfer.items)
        .filter(item => item.kind === "file")
        .map(item => item.webkitGetAsEntry?.() || item.getAsFile());
      this.stopped = false;
      this.reading = true;
      try {
        for (const entry of entries) {
          if (this.stopped) break;
          if (entry instanceof File) append(entry.name, entry);
          else if (entry) await readEntry(entry, "", append, () => this.stopped);
          else this.warning = this.labels.unreadable;
        }
      } catch {
        this.warning = this.labels.unreadable;
      } finally {
        this.reading = false;
        this.confirmation = null;
      }
    },
    confirm() {
      const action = this.confirmation;
      this.confirmation = null;
      if (action === "replace") this.run(true);
      if (action === "stop") {
        this.stopped = true;
        this.cancelRequests();
      }
    },
    async run(overwrite) {
      if (this.busy) return;
      this.failedOnly = false;
      this.running = this.started = true;
      this.stopped = false;
      const batch = this.items.filter(item => overwrite ? item.state === "exists" :
        this.counts.queued ? item.state === "queued" : ["failed", "cancelled"].includes(item.state));
      // Keep running totals instead of walking the whole queue on every XHR event.
      this.batchSaved = this.savedBytes;
      this.batchCounts = { ...this.counts };
      let changed = false;
      let next = 0;
      const worker = async () => {
        while (!this.stopped && next < batch.length) {
          const item = batch[next++];
          this.batchCounts[item.state]--;
          if (!this.batchCounts.failed) this.failedOnly = false;
          item.loaded = 0;
          item.error = "";
          this.inFlight.push(item);
          let result;
          try {
            result = await this.uploadItem(item, overwrite);
          } catch {
            result = { error: "interrupted" };
          }
          this.inFlight.splice(this.inFlight.indexOf(item), 1);
          if (result.saved) {
            item.state = "saved";
            this.batchSaved += item.file?.size || 0;
            changed = true;
          } else if (result.error === "exists") {
            item.state = "exists";
          } else {
            item.state = this.stopped ? "cancelled" : "failed";
            item.error = this.stopped ? "" : this.labels[result.error] || this.labels.storage;
            if (result.error === "quota" && !this.invited) item.error += " " + bytes(result.remaining);
            if (["session", "stale"].includes(result.error)) {
              this.stopped = true;
              this.cancelRequests();
            }
          }
          this.batchCounts[item.state] = (this.batchCounts[item.state] || 0) + 1;
        }
      };
      try {
        await Promise.all(Array.from({ length: Math.min(batch.length, this.concurrency) }, worker));
        if (!overwrite) {
          for (const item of batch.slice(next)) {
            item.state = "cancelled";
            item.error = "";
          }
        }
      } finally {
        this.batchCounts = null;
        this.running = false;
        this.confirmation = null;
        if (changed) this.$emit("finished");
      }
    },
    async uploadItem(item, overwrite) {
      item.state = "checking";
      let result;
      if (this.direct && item.file?.size && item.file.size >= this.directMin) {
        result = await this.directTransfer(item, overwrite);
      } else if (item.file?.size >= this.checkBytes) {
        result = await this.transfer(item, overwrite, "check");
      }
      if (this.stopped || (result && !result.ready && result.mode !== "relay")) return result;
      item.loaded = 0;
      item.state = "sending";
      return this.transfer(item, overwrite);
    },
    sendPart(item, url, blob) {
      // Never forward StarDrive headers, cookies or the destination key to storage.
      return new Promise(resolve => {
        const xhr = new XMLHttpRequest();
        xhr.open("PUT", url);
        let loaded = 0;
        let timer;
        const watchdog = () => {
          clearTimeout(timer);
          timer = setTimeout(() => xhr.abort(), this.partTimeout);
        };
        xhr.upload.onprogress = event => {
          item.loaded += event.loaded - loaded;
          loaded = event.loaded;
          watchdog();
        };
        xhr.onloadend = () => {
          clearTimeout(timer);
          this.requests.delete(xhr);
          resolve(xhr.status >= 200 && xhr.status < 300);
        };
        xhr.send(blob);
        this.requests.add(xhr);
        watchdog();
      }).catch(() => false);
    },
    async directTransfer(item, overwrite) {
      const control = (action, token) => this.transfer(item, overwrite, "direct/" + action, token);
      let plan = await control("start");
      if (plan.mode !== "direct") return plan;
      const token = plan.token;
      let offset = 0;
      while (!this.stopped) {
        item.state = "sending";
        const results = await Promise.all(plan.urls.map(url => {
          const part = item.file.slice(offset, offset + plan.partSize);
          offset += part.size;
          return this.sendPart(item, url, part);
        }));
        if (this.stopped || !results.every(Boolean)) break;
        if (offset === item.file.size) {
          item.state = "verifying";
          item.commitToken = token;
          // Only the server knows when part verification has finished.
          try { return await control("complete", token); }
          finally { item.commitToken = ""; }
        }
        plan = await control("parts", token);
        if (plan.mode !== "direct") return plan;
      }
      const result = await control("abort", token);
      if (this.stopped || !result.aborted) return { error: result.error || "interrupted" };
      // A blocked origin / missing CORS rule usually affects the entire queue.
      this.direct = false;
      return { mode: "relay" };
    },
    transfer(item, overwrite, action = "", token = "") {
      return new Promise(resolve => {
        const xhr = new XMLHttpRequest();
        const url = (window.path_prefix || "") + "/api/upload";
        xhr.open(action ? "POST" : "PUT", action ? url + "/" + action : url);
        xhr.responseType = "json";
        xhr.setRequestHeader("X-Upload-Destination", this.destination);
        if (token) xhr.setRequestHeader("X-Upload-Token", token);
        xhr.setRequestHeader("X-Upload-Path", encodeURIComponent(item.path));
        xhr.setRequestHeader("X-Upload-Size", String(item.file?.size || 0));
        if (item.hidden && !this.ignoreHidden) xhr.setRequestHeader("X-Upload-Include-Hidden", "1");
        if (!item.file) xhr.setRequestHeader("X-Upload-Directory", "1");
        if (overwrite) xhr.setRequestHeader("X-Upload-Overwrite", "1");
        if (!action) {
          xhr.upload.onprogress = event => { item.loaded = event.loaded; };
          xhr.upload.onload = () => { item.state = "saving"; };
        }
        xhr.onload = () => {
          if (xhr.status === 200 && xhr.response) resolve(xhr.response);
          else resolve({ error: xhr.response?.error || ({401: "session", 403: "denied", 413: "tooLarge"})[xhr.status],
                         remaining: xhr.response?.remaining });
        };
        xhr.onerror = xhr.onabort = () => resolve({ error: "interrupted" });
        xhr.onloadend = () => this.requests.delete(xhr);
        xhr.send(action ? null : item.file);
        if (action !== "direct/abort") this.requests.add(xhr);
      }).catch(() => ({ error: "interrupted" }));
    },
  },
};
