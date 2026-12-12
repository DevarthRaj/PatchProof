const phrases = {
    Scanning: ["Sniffing around…", "Peeking in…", "Eyes wide!"],
    Sorting: ["Blob by blob", "Untangling…", "Big ones first"],
    Drafting: ["Gooey scribbles", "Cooking fixes…", "Hmm, wording…"],
    Verifying: ["Poke, poke", "Squinting hard", "No sneaky bugs"],
};

const progress = document.querySelector("[data-scan-progress]");
const caption = document.querySelector("[data-slime-caption]");
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");
const theme = document.getElementById("dark-theme");
const systemTheme = matchMedia("(prefers-color-scheme: dark)");
let phase;
let phaseStart = performance.now();
let phraseTimer;

function currentPhase() {
    const name = progress?.dataset.phase;
    return Object.hasOwn(phrases, name) ? name : "Scanning";
}

if (caption) {
    const updateCaption = () => {
        const next = currentPhase();
        if (phase === next) return;
        phase = next;
        phaseStart = performance.now();
        const lines = phrases[next];
        let index = 0;
        caption.textContent = lines[index];
        clearInterval(phraseTimer);
        phraseTimer = setInterval(() => {
            index = (index + 1) % lines.length;
            caption.textContent = lines[index];
        }, 1800);
    };
    updateCaption();
    new MutationObserver(updateCaption).observe(progress, { attributeFilter: ["data-phase"] });
}

const stage = document.querySelector("[data-slime]");
if (stage) {
    import("./vendor/three/three.module.min.js")
        .then(three => mountSlime(three, stage))
        .catch(() => {
            stage.querySelector("canvas")?.remove();
            stage.classList.remove("is-webgl");
        });
}

function blobGeometry(three) {
    const geometry = new three.SphereGeometry(1, 56, 40);
    const position = geometry.attributes.position;
    for (let i = 0; i < position.count; i++) {
        const x = position.getX(i), y = position.getY(i), z = position.getZ(i);
        const angle = Math.atan2(z, x);
        const width = 1.04 - .22 * y + .07 * Math.cos(3 * angle) * (1 - y * y);
        const height = y < -.6 ? -.62 + (y + .6) * .19 : y + .02 * Math.sin(2 * angle) * (1 - y * y);
        position.setXYZ(i, x * width, height * .9, z * width * .83);
    }
    geometry.computeVertexNormals();
    return geometry;
}

function textureCanvas(three, width, height) {
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const texture = new three.CanvasTexture(canvas);
    texture.colorSpace = three.SRGBColorSpace;
    return { context: canvas.getContext("2d"), texture };
}

function studioReflection(three) {
    const { context, texture } = textureCanvas(three, 256, 128);
    context.fillStyle = "#394a72";
    context.fillRect(0, 0, 256, 128);
    for (const [x, y, rx, ry, color] of [
        [69, 30, 84, 37, "#ffffff"],
        [193, 50, 37, 30, "#a6f4ff"],
        [129, 93, 65, 32, "#ad96ff"],
    ]) {
        context.save();
        context.translate(x, y);
        context.scale(rx, ry);
        const glow = context.createRadialGradient(0, 0, 0, 0, 0, 1);
        glow.addColorStop(0, color);
        glow.addColorStop(1, "transparent");
        context.fillStyle = glow;
        context.fillRect(-1, -1, 2, 2);
        context.restore();
    }
    context.fillStyle = "#ffffff";
    context.fillRect(56, 22, 25, 12);
    texture.mapping = three.EquirectangularReflectionMapping;
    return texture;
}

function makeVisor(three, blob) {
    const shape = new three.Shape();
    shape.moveTo(-.9, .27);
    for (const [x, y] of [[-.73,.33], [-.25,.24], [0,.13], [.25,.24], [.73,.33], [.9,.27], [.84,-.1]]) {
        shape.lineTo(x, y);
    }
    shape.quadraticCurveTo(.79, -.23, .5, -.29);
    for (const [x, y] of [[.24,-.23], [0,-.13], [-.24,-.23], [-.5,-.29]]) shape.lineTo(x, y);
    shape.quadraticCurveTo(-.79, -.23, -.84, -.1);
    shape.closePath();

    const depth = x => .98 - .24 * x * x;
    const bend = (geometry, display = false) => {
        const position = geometry.attributes.position;
        for (let i = 0; i < position.count; i++) {
            const x = position.getX(i), y = position.getY(i);
            position.setZ(i, position.getZ(i) + depth(x) + (display ? .049 : 0));
            if (display) geometry.attributes.uv.setXY(i, (x + .92) / 1.84, (y + .33) / .66);
        }
        geometry.computeVertexNormals();
        return geometry;
    };

    const shell = new three.Mesh(bend(new three.ExtrudeGeometry(shape, {
        depth: .02, bevelThickness: .02, bevelSize: .035, bevelSegments: 3, curveSegments: 14,
    })), new three.MeshPhysicalMaterial({
        color: "#0c1b37", roughness: .29, metalness: .68, clearcoat: 1,
    }));
    const outline = new three.LineLoop(
        new three.BufferGeometry().setFromPoints(shape.getPoints(18).map(({x,y}) => new three.Vector3(x, y, depth(x) + .055))),
        new three.LineBasicMaterial(),
    );
    const { context, texture } = textureCanvas(three, 288, 100);
    const display = new three.Mesh(bend(new three.ShapeGeometry(shape, 18), true), new three.MeshBasicMaterial({
        map: texture, transparent: true, depthWrite: false, toneMapped: false,
    }));
    const group = new three.Group();
    group.position.y = .085;
    group.add(shell, outline, display);
    blob.add(group);
    return { context, texture, outline };
}

function drawVisor({ context, texture }, mode, t, rim) {
    context.clearRect(0, 0, 288, 100);
    context.fillStyle = "rgba(44, 123, 245, .19)";
    context.fillRect(0, 0, 288, 100);
    context.fillStyle = "rgba(124, 193, 255, .23)";
    for (let x = 8; x < 288; x += 10) {
        for (let y = 8; y < 100; y += 10) context.fillRect(x, y, 1, 1);
    }

    const sweep = (t * (mode === "Verifying" ? 230 : 100)) % 350 - 30;
    const beam = context.createLinearGradient(sweep - 23, 0, sweep + 23, 0);
    beam.addColorStop(0, "transparent");
    beam.addColorStop(.5, "rgba(80, 196, 255, .49)");
    beam.addColorStop(1, "transparent");
    context.fillStyle = beam;
    context.fillRect(sweep - 23, 0, 46, 100);

    const offset = Math.sin(t * 3.5) * (mode === "Scanning" ? 11 : 4);
    const height = Math.sin(t * 1.7) > .995 ? 2 : mode === "Verifying" ? 7 : 21;
    context.fillStyle = rim;
    context.shadowColor = rim;
    context.shadowBlur = 12;
    for (const x of [78, 192]) {
        context.beginPath();
        context.roundRect(x + offset, 49 - height / 2, 23, height, Math.min(7, height / 2));
        context.fill();
    }
    context.shadowBlur = 0;
    if (mode === "Drafting") {
        for (let i = 0; i <= Math.floor(t * 5) % 3; i++) context.fillRect(231 + i * 7, 66, 3, 3);
    }
    texture.needsUpdate = true;
}

function moveBlob(blob, mode, t, mini) {
    const sin = Math.sin;
    const step = sin(t * 4.2);
    let x = 0, y = .08, z = 0, turn = 0, lean = 0, stretch = 1;
    if (mini) {
        y += sin(t * 2.8) * .15;
        turn = sin(t * 1.5) * .26;
    } else if (mode === "Scanning") {
        x = sin(t * 3) * .19;
        y += sin(t * 5) * .06;
        turn = sin(t * 3) * .48;
        lean = sin(t * 3) * -.1;
    } else if (mode === "Sorting") {
        x = step * .21;
        y += Math.abs(step) * .2;
        lean = step * -.19;
        stretch = 1 + .13 * Math.cos(t * 8.4);
    } else if (mode === "Drafting") {
        x = sin(t * 4.8) * .13;
        y += sin(t * 9.6) * .095;
        turn = sin(t * 4.8) * .29;
        lean = Math.cos(t * 4.8) * .13;
    } else {
        const poke = Math.pow(Math.max(0, step), 6);
        z = poke * .34;
        y -= poke * .09;
        stretch = 1 - poke * .14;
        turn = sin(t * 2) * .12;
    }
    blob.position.set(x, y, z);
    blob.rotation.set(0, turn, lean);
    const zoom = 1 + z * .38;
    blob.scale.set((1 - (stretch - 1) * .56) * zoom, stretch * zoom, 1 + z * .2);
}

function mountSlime(three, element) {
    const mini = element.dataset.slime === "mini";
    const renderer = new three.WebGLRenderer({ alpha: true, antialias: true, powerPreference: "low-power" });
    renderer.setClearColor(0, 0);
    renderer.setPixelRatio(Math.min(devicePixelRatio, mini ? 2 : 1.65));
    renderer.domElement.setAttribute("aria-hidden", "true");

    const scene = new three.Scene();
    scene.environment = studioReflection(three);
    const camera = new three.OrthographicCamera(-1, 1, 1, -1, .1, 20);
    camera.position.set(0, .85, 5.5);
    camera.lookAt(0, .12, 0);

    const light = new three.HemisphereLight("#e9f7ff", "#4c5eb8", 2);
    const key = new three.DirectionalLight("#f1fbff", 2.3);
    key.position.set(-3, 4, 4);
    const edge = new three.DirectionalLight("#76dfff", 1.1);
    edge.position.set(3, 2, -3);
    scene.add(light, key, edge);

    const body = new three.MeshPhysicalMaterial({
        roughness: .24, metalness: .16, clearcoat: 1, clearcoatRoughness: .16, envMapIntensity: .8,
    });
    const blob = new three.Group();
    blob.add(new three.Mesh(blobGeometry(three), body));
    scene.add(blob);
    const visor = makeVisor(three, blob);
    let rim;
    let frame = 0;
    let lastDraw = -Infinity;
    let contextAvailable = true;

    const hero = element.dataset.slime === "hero";
    let aimX = 0, aimY = 0, yaw = 0, pitch = 0, bounceStart = -Infinity;
    if (hero) {
        const jiggle = () => { bounceStart = performance.now(); };
        element.addEventListener("pointerenter", jiggle);
        element.addEventListener("pointerdown", jiggle);
        element.addEventListener("pointermove", event => {
            const rect = element.getBoundingClientRect();
            aimX = (event.clientX - rect.left) / rect.width * 2 - 1;
            aimY = (event.clientY - rect.top) / rect.height * 2 - 1;
        });
        element.addEventListener("pointerleave", () => { aimX = aimY = 0; });
    }

    function render(now) {
        if (!contextAvailable) return;
        const mode = currentPhase();
        const time = reduceMotion.matches ? 0 : (now - phaseStart) / 1000;
        if (hero) {
            const elapsed = (now - bounceStart) / 1000;
            const bounce = reduceMotion.matches || elapsed > 1.5 ? 0 : Math.sin(elapsed * 21) * Math.exp(-elapsed * 4);
            yaw += (aimX * .52 - yaw) * .19;
            pitch += (aimY * .23 - pitch) * .19;
            blob.rotation.set(reduceMotion.matches ? 0 : pitch, reduceMotion.matches ? 0 : yaw, .1 + bounce * .12);
            blob.scale.set(1 - bounce * .1, 1 + bounce * .17, 1);
            blob.position.y = .06 + .027 * Math.sin(time * 1.8);
        } else {
            moveBlob(blob, mode, time, mini);
        }
        drawVisor(visor, mode, time, rim);
        renderer.render(scene, camera);
    }

    function setPalette() {
        const css = getComputedStyle(element);
        body.color.set(css.getPropertyValue("--slime-body").trim());
        rim = css.getPropertyValue("--slime-rim").trim();
        visor.outline.material.color.set(rim);
        render(performance.now());
    }

    function resize() {
        const width = element.clientWidth, height = element.clientHeight;
        if (!width || !height) return;
        const ratio = width / height;
        const horizontal = Math.max((hero ? .96 : mini ? 1.12 : 1.28) * ratio, 1.45);
        camera.left = -horizontal;
        camera.right = horizontal;
        camera.top = horizontal / ratio;
        camera.bottom = -camera.top;
        camera.updateProjectionMatrix();
        renderer.setSize(width, height, false);
        render(performance.now());
    }

    function drawFrame(now) {
        frame = 0;
        if (now - lastDraw >= 32) {
            render(now);
            lastDraw = now;
        }
        if (contextAvailable && !reduceMotion.matches && !document.hidden) frame = requestAnimationFrame(drawFrame);
    }

    function updateMotion() {
        if (frame) cancelAnimationFrame(frame);
        frame = 0;
        lastDraw = -Infinity;
        if (contextAvailable && !document.hidden) drawFrame(performance.now());
    }

    element.append(renderer.domElement);
    setPalette();
    resize();
    element.classList.add("is-webgl");
    new ResizeObserver(resize).observe(element);
    new MutationObserver(setPalette).observe(theme, { attributeFilter: ["media"] });
    if (progress) new MutationObserver(updateMotion).observe(progress, { attributeFilter: ["data-phase"] });
    theme.addEventListener("load", setPalette);
    systemTheme.addEventListener("change", () => requestAnimationFrame(setPalette));
    reduceMotion.addEventListener("change", updateMotion);
    document.addEventListener("visibilitychange", updateMotion);
    renderer.domElement.addEventListener("webglcontextlost", event => {
        event.preventDefault();
        contextAvailable = false;
        element.classList.remove("is-webgl");
        updateMotion();
    });
    renderer.domElement.addEventListener("webglcontextrestored", () => {
        contextAvailable = true;
        element.classList.add("is-webgl");
        resize();
        updateMotion();
    });
    updateMotion();
}
