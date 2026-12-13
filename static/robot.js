const stage = document.querySelector("[data-robot]");
const progress = document.querySelector("[data-scan-progress]");
const caption = document.querySelector("[data-robot-caption]");
const motion = matchMedia("(prefers-reduced-motion: reduce)");
const phases = {
    Scanning: [.26, .03],
    Sorting: [.15, .11],
    Drafting: [.38, .12],
    Verifying: [.24, -.06],
};
const phaseCode = {
    Reported: "report = get_scan(identifier)",
    Scanning: 'result = scan(report["url"], browser=browser, allowed_origin=scope)',
    Sorting: 'items = [classify(item) for item in result["violations"]]',
    Drafting: 'item["proposal"] = propose(item, **target_context(page, item))',
    Verifying: 'results = [verify(browser, result, item, proposal) for _, item, proposal in batch]',
};

if (stage) {
    import("./vendor/three/three.module.min.js")
        .then(three => mountRobot(three, stage))
        .catch(() => {
            stage.querySelector("canvas")?.remove();
            stage.classList.remove("is-webgl");
        });
}

function currentPhase() {
    const phase = progress?.dataset.phase;
    return Object.hasOwn(phases, phase) ? phases[phase] : phases.Scanning;
}

if (caption && progress) {
    const status = progress.querySelector("[data-poll]");
    const timer = progress.querySelector("#stopwatch");
    const delay = progress.querySelector("[data-robot-delay]");
    const updateCaption = () => {
        const message = status.textContent.trim();
        const seconds = timer.dataset.elapsedSeconds;
        const inProgress = Object.hasOwn(phaseCode, message);
        caption.parentElement.hidden = !inProgress;
        if (inProgress && caption.textContent !== phaseCode[message]) caption.textContent = phaseCode[message];
        delay.hidden = !(Number(seconds) >= 35 && inProgress);
    };
    updateCaption();
    const observer = new MutationObserver(updateCaption);
    observer.observe(status, { childList: true, characterData: true, subtree: true });
    observer.observe(timer, { attributeFilter: ["data-elapsed-seconds"] });
}

function roundedBox(three, width, height, depth, radius) {
    const geometry = new three.BoxGeometry(width, height, depth, 14, 14, 14);
    const { position, normal } = geometry.attributes;
    const inner = new three.Vector3(width / 2 - radius, height / 2 - radius, depth / 2 - radius);
    const point = new three.Vector3();
    const center = new three.Vector3();
    const direction = new three.Vector3();
    for (let i = 0; i < position.count; i++) {
        point.fromBufferAttribute(position, i);
        center.set(
            three.MathUtils.clamp(point.x, -inner.x, inner.x),
            three.MathUtils.clamp(point.y, -inner.y, inner.y),
            three.MathUtils.clamp(point.z, -inner.z, inner.z),
        );
        direction.copy(point).sub(center).normalize();
        point.copy(center).addScaledVector(direction, radius);
        position.setXYZ(i, point.x, point.y, point.z);
        normal.setXYZ(i, direction.x, direction.y, direction.z);
    }
    return geometry;
}

function makeRobot(three) {
    const body = new three.Group();
    const head = new three.Group();
    const shell = new three.MeshStandardMaterial({ color: "#3c4247", roughness: .63 });
    const joints = new three.MeshStandardMaterial({ color: "#30363b", roughness: .7 });
    const gasket = new three.MeshStandardMaterial({ color: "#181b1e", roughness: .61 });
    const screen = new three.MeshPhysicalMaterial({
        color: "#26292b", roughness: .48, clearcoat: .25, clearcoatRoughness: .35,
    });
    const display = new three.MeshBasicMaterial({ color: "#f3f4f1", toneMapped: false });

    function part(group, material, dimensions, position) {
        const mesh = new three.Mesh(roundedBox(three, ...dimensions), material);
        mesh.position.set(...position);
        group.add(mesh);
        return mesh;
    }

    part(body, shell, [.73, .66, .53, .20], [0, -.59, -.02]);
    const feet = [];
    const arms = [];
    for (const side of [-1, 1]) {
        feet.push(part(body, joints, [.30, .32, .41, .12], [side * .17, -.87, .025]));
        const arm = part(body, joints, [.23, .29, .28, .10], [side * .36, -.53, -.02]);
        arm.rotation.z = side * .18;
        arms.push(arm);
    }
    part(body, gasket, [.37, .17, .33, .07], [0, -.25, -.025]);

    head.position.set(0, .36, -.035);
    part(head, shell, [1.83, 1.42, 1.23, .43], [0, 0, -.08]);
    const bezel = part(head, gasket, [1.55, 1.16, .57, .27], [0, -.01, .45]);
    bezel.scale.z = .23 / .57;
    const face = part(head, screen, [1.45, 1.05, .49, .235], [0, -.02, .52]);
    face.scale.z = .19 / .49;
    for (const side of [-1, 1]) {
        part(head, joints, [.20, .43, .34, .086], [side * .84, -.03, -.16]);
    }
    const eyes = [-1, 1].map(side =>
        part(head, display, [.235, .245, .047, .022], [side * .154, -.19, .625])
    );
    body.add(head);
    return { body, head, eyes, feet, arms };
}

function contactShadow(three) {
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 64;
    const context = canvas.getContext("2d");
    const fade = context.createRadialGradient(32, 32, 1, 32, 32, 32);
    fade.addColorStop(0, "#151c2877");
    fade.addColorStop(.42, "#151c283d");
    fade.addColorStop(1, "#151c2800");
    context.fillStyle = fade;
    context.fillRect(0, 0, 64, 64);
    const shadow = new three.Mesh(new three.PlaneGeometry(2.52, 1.57),
        new three.MeshBasicMaterial({ map: new three.CanvasTexture(canvas), transparent: true, depthWrite: false }));
    shadow.rotation.x = -Math.PI / 2;
    shadow.position.set(.12, -1.035, -.08);
    return shadow;
}

function makeComputer(three) {
    const computer = new three.Group();
    const caseMaterial = new three.MeshStandardMaterial({ color: "#777b77", roughness: .76 });
    const screen = new three.MeshStandardMaterial({ color: "#162833", roughness: .67 });
    const key = new three.MeshStandardMaterial({ color: "#454c4b", roughness: .82 });
    const text = new three.MeshBasicMaterial({ color: "#a3cbb7" });
    function part(material, dimensions, position) {
        const mesh = new three.Mesh(roundedBox(three, ...dimensions), material);
        mesh.position.set(...position);
        computer.add(mesh);
    }
    part(caseMaterial, [.76, .54, .43, .075], [0, .34, -.06]);
    part(screen, [.57, .36, .055, .025], [0, .36, .169]);
    part(caseMaterial, [.76, .085, .58, .037], [0, .045, .11]);
    part(key, [.57, .023, .24, .009], [0, .095, .21]);
    for (const [index, width] of [.31, .22, .28].entries()) {
        part(text, [width, .018, .012, .005], [-.21 + width / 2, .43 - index * .059, .201]);
    }
    computer.position.y = -1.03;
    computer.rotation.y = -.18;
    return computer;
}

function mountRobot(three, element) {
    const renderer = new three.WebGLRenderer({ alpha: true, antialias: true, powerPreference: "low-power" });
    renderer.setClearColor(0, 0);
    renderer.setPixelRatio(Math.min(devicePixelRatio, 1.5));
    renderer.toneMapping = three.ACESFilmicToneMapping;
    renderer.domElement.setAttribute("aria-hidden", "true");

    const scene = new three.Scene();
    const camera = new three.OrthographicCamera(-1, 1, 1, -1, .1, 20);
    camera.position.set(0, .93, 6);
    camera.lookAt(0, .01, 0);
    const key = new three.DirectionalLight("#faf7f0", 2.8);
    key.position.set(-3.5, 5, 4);
    const edge = new three.DirectionalLight("#dbe8f0", 1.7);
    edge.position.set(3, 3, -4);
    const fill = new three.DirectionalLight("#e4eaf0", .45);
    fill.position.set(4, 1.3, 3);
    const robot = makeRobot(three);
    const shadow = contactShadow(three);
    const computer = makeComputer(three);
    const computerShadow = shadow.clone();
    computerShadow.scale.set(.45, .52, 1);
    scene.add(robot.body, shadow, computer, computerShadow,
        new three.HemisphereLight("#fffefa", "#8d98a1", 1.7), key, edge, fill);

    const started = performance.now();
    let frame = 0;
    let lastDraw = -Infinity;
    let available = true;
    let pointerX = 0;
    let pointerY = 0;
    let nearPointer = false;
    let hopAnchor;
    let hopStarted = -Infinity;
    let lastIdleHop = 0;
    let worldPerPixel = 0;
    let lastPose = started;
    let stride = 0;
    let walking = 0;

    function render(now) {
        if (!available) return;
        const resting = motion.matches;
        const time = resting ? 0 : (now - started) / 1000;
        const elapsed = Math.min(.075, Math.max(0, (now - lastPose) / 1000));
        lastPose = now;
        const [phaseYaw, phasePitch] = currentPhase();
        const { position } = robot.body;
        const faceCursor = !resting && nearPointer;
        const ease = resting ? 1 : 1 - Math.exp(-3.2 * elapsed);
        const left = -Math.max(0, Math.min(1.1, camera.right - 1.05));
        const right = Math.max(0, Math.min(.95, computer.position.x - 1.06));
        const patrol = Math.sin(time * .84);
        const direction = faceCursor ? pointerX : patrol;
        const targetX = resting ? 0 : Math.max(left, Math.min(right, direction * 1.08));
        const dx = targetX - position.x;
        position.x += dx * ease;
        walking = three.MathUtils.lerp(walking, Math.min(1, Math.abs(dx) * 3), ease);
        stride += Math.abs(dx * ease) * 16;
        if (!resting && time - lastIdleHop >= 6.5 && now - hopStarted >= 1450) {
            lastIdleHop = time;
            if (!nearPointer) hopStarted = now;
        }
        const hopProgress = Math.min(1, (now - hopStarted) / 620);
        const hop = resting ? 0 : Math.sin(hopProgress * Math.PI) ** 2;
        const greeting = resting ? 0 : Math.sin(Math.min(1, time / 1.25) * Math.PI);
        position.y = hop * 18 * worldPerPixel + Math.abs(Math.sin(stride)) * .048 * walking;
        shadow.position.x = position.x + .12;
        const lean = faceCursor ? pointerX * .24 : 0;
        const heading = .23 + Math.tanh(dx * 5) * .55 + lean * .48;
        robot.body.rotation.y = three.MathUtils.lerp(robot.body.rotation.y, heading, ease);
        robot.body.rotation.z = Math.sin(stride) * .055 * walking;
        const yaw = resting ? .31 : (faceCursor ? .24 + lean : phaseYaw) + Math.sin(time * 1.14) * .07;
        const pitch = resting ? -.025 : (faceCursor ? pointerY * .2 : phasePitch)
            + Math.sin(time * 1.63) * .04;
        robot.head.rotation.y = three.MathUtils.lerp(robot.head.rotation.y, yaw - robot.body.rotation.y, ease);
        robot.head.rotation.x = three.MathUtils.lerp(robot.head.rotation.x, pitch, ease);
        robot.head.rotation.z = -.035 + Math.sin(time * 1.3) * .035 - greeting * .07;
        robot.head.position.y = .36 + Math.sin(time * 1.8) * .025;
        for (const [index, foot] of robot.feet.entries()) {
            const swing = stride + index * Math.PI;
            foot.position.y = -.87 + Math.max(0, Math.sin(swing)) * .15 * walking;
            foot.position.z = .025 + Math.cos(swing) * .17 * walking;
            foot.rotation.x = -Math.sin(swing) * .22 * walking;
            const arm = robot.arms[index];
            const wave = index === 1 ? greeting : 0;
            arm.position.x = (index === 1 ? .36 : -.36) + wave * .24;
            arm.position.y = -.53 + wave * .23;
            arm.position.z = -.02 + wave * .12 + Math.cos(swing) * -.065 * walking;
            arm.rotation.x = -wave * .28 + Math.cos(swing) * .3 * walking;
            arm.rotation.z = (index === 1 ? .18 : -.18) + wave * (.9 + .35 * Math.sin(time * 14));
        }
        const blink = resting ? 1 : 1 - .91 * Math.max(0, 1 - Math.abs(time % 4.8 - 3.9) / .14);
        for (const eye of robot.eyes) eye.scale.y = blink;
        renderer.render(scene, camera);
    }

    function resize() {
        const width = element.clientWidth;
        const height = element.clientHeight;
        if (!width || !height) return;
        const ratio = width / height;
        const halfHeight = Math.max(1.29, 1.19 / ratio);
        camera.left = -halfHeight * ratio;
        camera.right = halfHeight * ratio;
        camera.top = halfHeight;
        camera.bottom = -halfHeight;
        worldPerPixel = (camera.right - camera.left) / width;
        computer.position.x = camera.right - .52;
        computerShadow.position.x = computer.position.x;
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
        if (available && !motion.matches && !document.hidden) frame = requestAnimationFrame(drawFrame);
    }

    function updateMotion() {
        cancelAnimationFrame(frame);
        frame = 0;
        lastDraw = -Infinity;
        if (available && !document.hidden) drawFrame(performance.now());
    }

    function clearPointer() {
        nearPointer = false;
        hopAnchor = undefined;
    }

    window.addEventListener("pointermove", event => {
        if (event.pointerType === "touch" || motion.matches) return;
        const rect = element.getBoundingClientRect();
        const x = (event.clientX - rect.left) / rect.width;
        const y = (event.clientY - rect.top) / rect.height;
        nearPointer = x >= -.2 && x <= 1.2 && y >= -.16 && y <= 1.55;
        if (!nearPointer) {
            clearPointer();
            return;
        }
        const now = performance.now();
        if (hopAnchor === undefined) hopAnchor = y;
        if (Math.abs(y - hopAnchor) > .48) {
            if (now - hopStarted >= 1400) hopStarted = now;
            hopAnchor = y;
        }
        pointerX = three.MathUtils.clamp(x * 2 - 1, -1, 1);
        pointerY = three.MathUtils.clamp(y * 2 - 1, -1, 1);
    }, { passive: true });
    window.addEventListener("pointerout", event => { if (!event.relatedTarget) clearPointer(); });
    window.addEventListener("blur", clearPointer);
    window.addEventListener("scroll", clearPointer, { passive: true });
    element.append(renderer.domElement);
    resize();
    element.classList.add("is-webgl");
    new ResizeObserver(resize).observe(element);
    motion.addEventListener("change", updateMotion);
    document.addEventListener("visibilitychange", updateMotion);
    renderer.domElement.addEventListener("webglcontextlost", event => {
        event.preventDefault();
        available = false;
        element.classList.remove("is-webgl");
        updateMotion();
    });
    renderer.domElement.addEventListener("webglcontextrestored", () => {
        available = true;
        element.classList.add("is-webgl");
        resize();
        updateMotion();
    });
    updateMotion();
}
