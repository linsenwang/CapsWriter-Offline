// 在隔离环境内跑随包录音脚本。模拟音频回调、权限延迟和键盘失联。
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";

const script = readFileSync(new URL("../Keyboard/Capture.html", import.meta.url), "utf8")
    .split("<script>")[1].split("</script>")[0];
const events = [];
let rate, node, watchdog, stopped, now = 0;
const track = {stop() { stopped = true; }};
const stream = {getTracks: () => [track], getAudioTracks: () => [track]};
let opened = 0, resumed = 0;
const mediaDevices = {getUserMedia: async () => { opened++; return stream; }};
const page = vm.createContext({
    btoa, navigator: {mediaDevices}, performance: {now: () => now},
    window: {webkit: {messageHandlers: {audio: {postMessage: event => events.push(event)}}},
             addEventListener() {}},
    setInterval(fn) { watchdog = fn; }, clearInterval() { watchdog = null; },
    AudioContext: class {
        sampleRate = rate;
        async resume() { resumed++; }
        async close() {}
        createMediaStreamSource() { return {connect() {}, disconnect() {}}; }
        createScriptProcessor() { return node = {connect() {}, disconnect() {}}; }
    }
});
vm.runInContext(script, page);
assert.equal(events.shift().kind, "ready");
assert.equal(opened + resumed, 0);

for (rate of [8000, 16000, 44100, 48000]) {
    stopped = false;
    await page.start("a");
    assert.equal(events.shift().kind, "started");
    const size = rate + 137;
    for (let i = 0; i < size; i += 1024) {
        const samples = new Float32Array(Math.min(size - i, 1024)).fill(0.25);
        node.onaudioprocess({inputBuffer: {getChannelData: () => samples},
                            outputBuffer: {getChannelData: () => new Float32Array(1024)}});
    }
    page.finishRecording("a");
    assert.ok(stopped && !watchdog);
    assert.equal(events.at(-1).kind, "final");
    assert.ok(events.every(event => Math.abs(event.rms - 0.25) < 1e-6));
    assert.equal(events.filter(e => e.kind === "audio").length, 10);
    const pcm = Buffer.concat(events.splice(0).map(e => Buffer.from(e.data, "base64")));
    assert.equal(pcm.length, 4 * Math.floor(size * 16000 / rate));
    for (let i = 0; i < pcm.length; i += 4) assert.equal(pcm.readFloatLE(i), 0.25);
}
await page.start("b");
page.finishRecording("a");
assert.ok(watchdog);
now = 4000;
watchdog();
assert.equal(events.pop().kind, "interrupted");
assert.equal(events.pop().kind, "started");
stopped = false;
const pending = page.start("c");
page.finishRecording("c", "cancel");
await pending;
assert.ok(stopped && !watchdog && events.length === 0);

// 麦克风授权未返回时已开始启动引擎。旧授权迟到不能打断新的录音。
let resolveOld;
const before = resumed;
mediaDevices.getUserMedia = () => new Promise(resolve => { resolveOld = resolve; });
const old = page.start("old");
assert.equal(resumed, before + 1);
page.finishRecording("old", "cancel");
mediaDevices.getUserMedia = async () => stream;
stopped = false;
await page.start("new");
let released = false;
resolveOld({getTracks: () => [{stop() { released = true; }}]});
await old;
assert.ok(released && !stopped);
assert.equal(events.length, 1);
assert.equal(events.shift().id, "new");
page.finishRecording("new", "cancel");
assert.ok(stopped && !watchdog);
console.log("预加载、并行启动、连续听写、采样率、末帧、超时和取消测试通过");

// 预备时不传音频，连续两次录音只开一次设备，不混入预备期或上一条的样本。
const countBefore = opened;
mediaDevices.getUserMedia = async () => { opened++; return stream; };
stopped = false;
await page.start("standby");
assert.equal(events.shift().kind, "warm");
const feed = value => node.onaudioprocess({
    inputBuffer: {getChannelData: () => new Float32Array(300).fill(value)},
    outputBuffer: {getChannelData: () => new Float32Array(300)}
});
for (const id of ["first", "second"]) {
    for (let i = 0; i < 30; ++i) feed(1);
    assert.equal(events.length, 0);
    await page.start(id);
    assert.equal(events.shift().kind, "started");
    feed(1);
    feed(0.5);
    page.finishRecording(id);
    const final = events.shift();
    assert.equal(final.id, id);
    const data = Buffer.from(final.data, "base64");
    assert.equal(data.length, 400);
    assert.equal(data.readFloatLE(0), 0.5);
    assert.equal(events.shift().kind, "warm");
}
assert.equal(opened, countBefore + 1);
page.closeAudio();
assert.ok(stopped && !watchdog);
console.log("麦克风复用、空闲不发送、跨句隔离与关闭检查通过");
