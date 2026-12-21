import * as THREE from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { VRMLoaderPlugin, VRMUtils } from '@pixiv/three-vrm';

const canvas = document.getElementById('c');
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.setClearColor(0x000000, 0);

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(28, 1, 0.1, 30);
const CAM_Y = 1.0, CAM_Z = 5.3;
camera.position.set(0, CAM_Y + 0.2, CAM_Z);
camera.lookAt(0, CAM_Y, 0);

scene.add(new THREE.AmbientLight(0x5f86c8, 1.3));
const key = new THREE.DirectionalLight(0xcfeaff, 2.4); key.position.set(1.5, 2.5, 3); scene.add(key);
const rim = new THREE.DirectionalLight(0x1e90ff, 3.0); rim.position.set(-2.5, 1.5, -2); scene.add(rim);
const under = new THREE.PointLight(0x2aa8ff, 6, 4); under.position.set(0, 0.3, 0.6); scene.add(under);

function resize() {
  const w = canvas.clientWidth || window.innerWidth, h = canvas.clientHeight || window.innerHeight;
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}
window.addEventListener('resize', resize); new ResizeObserver(resize).observe(canvas); resize();

let vrm = null, bones = {}, glowMats = [], eyes = [], speaking = false, level = 0, speakAmt = 0;
let blinkAt = 2.5, blink = 0;
const clock = new THREE.Clock();
window.avatar = {
  setSpeaking: (v) => { speaking = !!v; },
  setLevel: (v) => { level = Math.max(0, Math.min(1, +v || 0)); },
  isSpeaking: () => speaking,
};

const bin = Uint8Array.from(atob(window.TECHIE_VRM_B64), c => c.charCodeAt(0)).buffer;
const loader = new GLTFLoader();
loader.register(p => new VRMLoaderPlugin(p));
loader.parse(bin, '', (gltf) => {
  vrm = gltf.userData.vrm;
  VRMUtils.rotateVRM0(vrm);
  scene.add(vrm.scene);
  const h = vrm.humanoid;
  ['hips','spine','chest','neck','head','leftUpperArm','rightUpperArm']
    .forEach(n => { bones[n] = h.getNormalizedBoneNode(n); });
  vrm.scene.traverse(o => {
    if (o.isMesh) (Array.isArray(o.material) ? o.material : [o.material]).forEach(m => {
      if (m.name === 'glow' || m.name === 'beam') glowMats.push(m);
    });
  });
  // glowing eyes on the visor (head bone is at y=1.36; visor centre y=1.56, front z=0.22)
  const eyeMat = new THREE.MeshBasicMaterial({ color: 0x7defff });
  [-0.055, 0.055].forEach(x => {
    const e = new THREE.Mesh(new THREE.CapsuleGeometry(0.016, 0.05, 6, 12), eyeMat);
    e.position.set(x, 0.2, 0.226);
    bones.head.add(e); eyes.push(e);
  });
  window.__avatarReady = true; window.dispatchEvent(new Event('avatar-ready'));
}, (err) => { window.dispatchEvent(new CustomEvent('avatar-error', { detail: String(err) })); });

function frame() {
  requestAnimationFrame(frame);
  const dt = Math.min(clock.getDelta(), 0.05), t = clock.elapsedTime;
  speakAmt += ((speaking ? 1 : 0) - speakAmt) * Math.min(1, dt * 6);
  if (vrm) {
    const b = bones;
    const sp = speakAmt;
    if (b.chest) { b.chest.rotation.x = Math.sin(t * 1.6) * 0.012 + sp * Math.sin(t * 3.1) * 0.05;
                   b.chest.rotation.z = sp * Math.sin(t * 2.3) * 0.04; }
    if (b.spine) b.spine.rotation.y = Math.sin(t * 0.4) * 0.04 + sp * Math.sin(t * 1.7) * 0.12;
    if (b.hips)  b.hips.position.y = sp * Math.abs(Math.sin(t * 4.2)) * 0.025;
    if (b.head) {
      b.head.rotation.y = Math.sin(t * 0.55) * 0.14 + sp * Math.sin(t * 2.2) * 0.22;
      b.head.rotation.x = Math.sin(t * 0.8) * 0.03 + sp * (Math.sin(t * 6.5) * 0.09 + 0.03);
      b.head.rotation.z = Math.sin(t * 0.35) * 0.02 + sp * Math.sin(t * 3.0) * 0.06;
    }
    // arm gestures while talking
    if (b.leftUpperArm)  { b.leftUpperArm.rotation.z  = -sp * (0.18 + 0.22 * Math.sin(t * 4.6));
                           b.leftUpperArm.rotation.x  =  sp * 0.15 * Math.sin(t * 3.3); }
    if (b.rightUpperArm) { b.rightUpperArm.rotation.z =  sp * (0.18 + 0.22 * Math.sin(t * 4.6 + 1.6));
                           b.rightUpperArm.rotation.x =  sp * 0.15 * Math.sin(t * 3.3 + 1.2); }
    const talk = speakAmt * (0.55 + 0.45 * Math.abs(Math.sin(t * 9.0)) * (0.6 + 0.4 * level));
    glowMats.forEach(m => { m.emissiveIntensity = 0.9 + 0.5 * Math.sin(t * 2.0) + talk * 2.2; });
    // blink + speaking eye pulse
    if (t > blinkAt) { blink = 1; blinkAt = t + 2.5 + Math.random() * 3; }
    blink = Math.max(0, blink - dt * 9);
    const open = 1 - Math.sin(blink * Math.PI) * 0.92;
    const sy = open * (1 + speakAmt * 0.35 * Math.sin(t * 11.0));
    eyes.forEach(e => { e.scale.set(1 + speakAmt * 0.15, Math.max(0.08, sy), 1); });
    vrm.scene.position.y = Math.sin(t * 1.1) * 0.015;
    vrm.scene.rotation.y = speakAmt * Math.sin(t * 1.3) * 0.12;
    vrm.update(dt);
  }
  renderer.render(scene, camera);
}
frame();