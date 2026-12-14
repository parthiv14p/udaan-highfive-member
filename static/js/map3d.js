(function () {
  "use strict";

  var LANDMARKS = [
    {
      id: "hub",
      name: "Conference Resort Hub",
      shortName: "Resort Hub",
      tag: "Main Courtyard · Desk",
      color: "#c81e6a",
      x: 0,
      y: 26,
      z: 0,
      yaw: 0.62,
      pitch: 0.56,
      zoom: 1.15,
      shuttle: "Central Hub · Registration Desk & Courtyard Dining",
      desc: "Check-in, badge pickup, Regular/Jain courtyard dining counters, Hospitality Helpdesk (+91 91043 14103), and shuttle boarding bay.",
      gmapsUrl: "https://www.google.com/maps/@26.9157,70.9083,380a,35y,45t/data=!3m1!1e3"
    },
    {
      id: "diwan",
      name: "Diwan Hall Auditorium",
      shortName: "Diwan Hall",
      tag: "Plenary & BoD Meets",
      color: "#9333ea",
      x: 92,
      y: 34,
      z: -62,
      yaw: 0.25,
      pitch: 0.52,
      zoom: 1.25,
      shuttle: "2 min walk across Palm Promenade",
      desc: "Main plenary sessions, District Keynote speakers, Live Stage Polls, and Zone President & BoD strategy meets.",
      gmapsUrl: "https://www.google.com/maps/@26.9163,70.9101,350a,35y,35t/data=!3m1!1e3"
    },
    {
      id: "fort",
      name: "Sonar Quila (Jaisalmer Fort)",
      shortName: "Sonar Quila",
      tag: "UNESCO Living Fort",
      color: "#f59e0b",
      x: 205,
      y: 78,
      z: 118,
      yaw: -0.58,
      pitch: 0.48,
      zoom: 1.18,
      shuttle: "10 min shuttle from Hub Gate 2",
      desc: "World-famous Golden Sandstone Citadel above Trikuta Hill. Sunrise heritage walk, rooftop chai & palace courtyard photo ops.",
      gmapsUrl: "https://www.google.com/maps/@26.9124,70.9122,420a,35y,39t/data=!3m1!1e3"
    },
    {
      id: "haveli",
      name: "Patwon Ki Haveli & Bazaar",
      shortName: "Patwon Haveli",
      tag: "Carved Sandstone · Crafts",
      color: "#0ea5e9",
      x: 118,
      y: 52,
      z: 175,
      yaw: -0.95,
      pitch: 0.50,
      zoom: 1.25,
      shuttle: "12 min auto / shuttle · Bazaar lanes",
      desc: "Five-story sculpted sandstone havelis & historic bazaar stalls for bandhani stoles, mirrorwork juttis & brass souvenirs.",
      gmapsUrl: "https://www.google.com/maps/@26.9168,70.9145,350a,35y,42t/data=!3m1!1e3"
    },
    {
      id: "dunes",
      name: "Sam Sand Dunes Gala Stage",
      shortName: "Sam Dunes",
      tag: "Sunset Safari & Gala",
      color: "#ec4899",
      x: -205,
      y: 44,
      z: -78,
      yaw: 1.15,
      pitch: 0.46,
      zoom: 1.12,
      shuttle: "Conference Coaches · Depart 5:00 PM sharp",
      desc: "Golden Thar desert dunes with camel safari, Kalbeliya folk dance, desert bonfire & UDAAN Gala DJ stage under the stars.",
      gmapsUrl: "https://www.google.com/maps/@26.8286,70.5432,520a,35y,45t/data=!3m1!1e3"
    }
  ];

  var ROUTE_PTS = [
    [-205, 5, -78],
    [-110, 2, -45],
    [0, 1, 0],
    [92, 1, -62],
    [130, 1, 45],
    [118, 2, 175],
    [205, 16, 118]
  ];

  var canvas = document.getElementById("udaan-3d-canvas");
  if (!canvas) return;

  var ctx = canvas.getContext("2d");
  var wrap = document.getElementById("udaan-3d-wrap");
  var cam = {
    yaw: 0.56,
    pitch: 0.55,
    zoom: 1.0,
    tx: 0,
    ty: 18,
    tz: 10
  };
  var target = {
    yaw: 0.56,
    pitch: 0.55,
    zoom: 1.0,
    tx: 0,
    ty: 18,
    tz: 10
  };
  var state = {
    selectedId: "hub",
    mode: "sunset",
    dragging: false,
    lastX: 0,
    lastY: 0,
    movedDist: 0,
    t: 0,
    pinHits: []
  };

  function resizeCanvas() {
    var dpr = Math.min(window.devicePixelRatio || 1, 2);
    var w = (wrap && wrap.clientWidth) || canvas.clientWidth || 360;
    var h = (wrap && wrap.clientHeight) || 340;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  function lerp(a, b, k) {
    return a + (b - a) * k;
  }

  function project(x, y, z, w, h) {
    var dx = x - cam.tx;
    var dy = y - cam.ty;
    var dz = z - cam.tz;

    var cy = Math.cos(cam.yaw);
    var sy = Math.sin(cam.yaw);
    var rx = dx * cy - dz * sy;
    var rz = dx * sy + dz * cy;

    var cp = Math.cos(cam.pitch);
    var sp = Math.sin(cam.pitch);
    var ry = dy * cp - rz * sp;
    var rz2 = dy * sp + rz * cp;

    var fov = Math.min(w, h) * 1.15 * cam.zoom;
    var depth = 580 - rz2;
    if (depth < 40) return null;
    var scale = fov / depth;
    return {
      x: w * 0.5 + rx * scale,
      y: h * 0.56 - ry * scale,
      depth: depth,
      scale: scale
    };
  }

  function addBox(faces, cx, cz, bw, bd, y0, y1, colors) {
    var hx = bw * 0.5;
    var hd = bd * 0.5;
    var v = [
      [cx - hx, y0, cz - hd],
      [cx + hx, y0, cz - hd],
      [cx + hx, y0, cz + hd],
      [cx - hx, y0, cz + hd],
      [cx - hx, y1, cz - hd],
      [cx + hx, y1, cz - hd],
      [cx + hx, y1, cz + hd],
      [cx - hx, y1, cz + hd]
    ];
    var defs = [
      { idx: [4, 5, 6, 7], c: colors.top },
      { idx: [0, 1, 5, 4], c: colors.n },
      { idx: [1, 2, 6, 5], c: colors.e },
      { idx: [2, 3, 7, 6], c: colors.s },
      { idx: [3, 0, 4, 7], c: colors.w }
    ];
    for (var i = 0; i < defs.length; i++) {
      var pts = defs[i].idx.map(function (k) { return v[k]; });
      faces.push({ pts: pts, fill: defs[i].c, stroke: colors.stroke || "rgba(0,0,0,0.08)" });
    }
  }

  function buildScene(isNight) {
    var faces = [];
    var sandC = isNight
      ? { top: "#2c1d3d", n: "#1e122d", e: "#241634", s: "#281a39", w: "#1a0f28", stroke: "rgba(255,255,255,0.04)" }
      : { top: "#eab676", n: "#cf8e4c", e: "#dca05f", s: "#f0c285", w: "#c28243", stroke: "rgba(120,60,20,0.12)" };
    var stoneC = isNight
      ? { top: "#483059", n: "#2b1939", e: "#3a244b", s: "#3e2850", w: "#241530", stroke: "rgba(245,185,66,0.2)" }
      : { top: "#f6d38b", n: "#c99242", e: "#dea856", s: "#e9bc6c", w: "#b88235", stroke: "rgba(120,75,20,0.22)" };
    var hubC = isNight
      ? { top: "#5c2751", n: "#381434", e: "#491d42", s: "#52204a", w: "#2c0f28", stroke: "rgba(236,72,153,0.28)" }
      : { top: "#fff2dc", n: "#d29668", e: "#e4ad80", s: "#f0c198", w: "#c08558", stroke: "rgba(110,45,30,0.18)" };

    // Ground platform tiles
    faces.push({
      pts: [[-300, 0, -230], [300, 0, -230], [300, 0, 240], [-300, 0, 240]],
      fill: isNight ? "#120a1f" : "#f5dfb8",
      stroke: isNight ? "rgba(245,185,66,0.18)" : "rgba(190,120,50,0.2)"
    });

    // Sam Sand Dunes undulating ridges (West sector)
    for (var row = 0; row < 4; row++) {
      var xBase = -265 + row * 38;
      for (var col = 0; col < 5; col++) {
        var zBase = -180 + col * 72;
        var crest = 14 + Math.sin(row * 1.4 + col * 1.1) * 9 + (row === 0 ? 10 : 0);
        faces.push({
          pts: [[xBase, 0, zBase], [xBase + 40, 0, zBase + 10], [xBase + 22, crest, zBase + 46], [xBase - 10, crest * 0.7, zBase + 32]],
          fill: (row + col) % 2 === 0 ? sandC.top : sandC.s,
          stroke: sandC.stroke
        });
      }
    }

    // Resort Hub U-shaped Palace & Glowing Pool (Center)
    addBox(faces, 0, -22, 66, 18, 0, 20, hubC);
    addBox(faces, -24, 2, 18, 36, 0, 17, hubC);
    addBox(faces, 24, 2, 18, 36, 0, 17, hubC);
    // Dome chhatri accents
    addBox(faces, -24, -22, 10, 10, 20, 27, { top: "#fbbf24", n: "#d97706", e: "#f59e0b", s: "#fbbf24", w: "#b45309", stroke: "rgba(0,0,0,0.15)" });
    addBox(faces, 24, -22, 10, 10, 20, 27, { top: "#fbbf24", n: "#d97706", e: "#f59e0b", s: "#fbbf24", w: "#b45309", stroke: "rgba(0,0,0,0.15)" });
    // Shimmering Pool
    faces.push({
      pts: [[-12, 1.5, -8], [12, 1.5, -8], [12, 1.5, 14], [-12, 1.5, 14]],
      fill: isNight ? "#06b6d4" : "#38bdf8",
      stroke: "#ffffff"
    });

    // Diwan Hall Auditorium (North-East of Hub)
    addBox(faces, 92, -62, 54, 42, 0, 24, hubC);
    addBox(faces, 92, -62, 34, 24, 24, 31, { top: "#c81e6a", n: "#831843", e: "#9d174d", s: "#be185d", w: "#6b0f36", stroke: "rgba(255,255,255,0.2)" });

    // Sonar Quila - Trikuta Hill & Citadel (East)
    addBox(faces, 205, 118, 102, 86, 0, 18, sandC);
    addBox(faces, 205, 118, 76, 62, 18, 44, stoneC);
    addBox(faces, 212, 112, 32, 28, 44, 62, stoneC);
    // 4 Corner Fort Bastions
    addBox(faces, 172, 92, 14, 14, 18, 52, stoneC);
    addBox(faces, 238, 92, 14, 14, 18, 52, stoneC);
    addBox(faces, 172, 144, 14, 14, 18, 52, stoneC);
    addBox(faces, 238, 144, 14, 14, 18, 52, stoneC);

    // Patwon Ki Haveli Cluster
    addBox(faces, 118, 175, 42, 30, 0, 34, stoneC);
    addBox(faces, 118, 175, 24, 18, 34, 46, stoneC);

    // Sam Sand Dunes Gala Stage & Bonfire
    addBox(faces, -205, -78, 50, 34, 4, 14, { top: "#4c1d95", n: "#3b0764", e: "#581c87", s: "#6b21a8", w: "#2e1065", stroke: "rgba(245,185,66,0.3)" });
    addBox(faces, -205, -92, 46, 8, 14, 38, { top: "#f59e0b", n: "#9d174d", e: "#be185d", s: "#ec4899", w: "#831843", stroke: "#fbbf24" });
    // Bonfire glow center
    faces.push({
      pts: [[-182, 5, -52], [-172, 5, -52], [-172, 5, -42], [-182, 5, -42]],
      fill: "#f97316",
      stroke: "#fef08a"
    });

    return faces;
  }

  function render() {
    var w = canvas.clientWidth || 360;
    var h = canvas.clientHeight || 340;
    var isNight = state.mode === "night";

    // Smooth camera interpolation
    cam.yaw = lerp(cam.yaw, target.yaw, 0.14);
    cam.pitch = lerp(cam.pitch, target.pitch, 0.14);
    cam.zoom = lerp(cam.zoom, target.zoom, 0.14);
    cam.tx = lerp(cam.tx, target.tx, 0.14);
    cam.ty = lerp(cam.ty, target.ty, 0.14);
    cam.tz = lerp(cam.tz, target.tz, 0.14);
    state.t += 0.016;

    // Sky Backdrop
    var sky = ctx.createLinearGradient(0, 0, 0, h);
    if (isNight) {
      sky.addColorStop(0, "#090414");
      sky.addColorStop(0.6, "#1a0b33");
      sky.addColorStop(1, "#2a1245");
    } else {
      sky.addColorStop(0, "#3a0e42");
      sky.addColorStop(0.45, "#a32762");
      sky.addColorStop(1, "#f4a261");
    }
    ctx.fillStyle = sky;
    ctx.fillRect(0, 0, w, h);

    // Sun / Moon orb positioned clear of HUD controls
    ctx.beginPath();
    ctx.arc(w * 0.66, h * 0.24, isNight ? 15 : 22, 0, Math.PI * 2);
    ctx.fillStyle = isNight ? "rgba(254, 240, 138, 0.88)" : "rgba(255, 224, 130, 0.92)";
    ctx.fill();

    // Project & depth-sort 3D geometry
    var rawFaces = buildScene(isNight);
    var projected = [];
    for (var i = 0; i < rawFaces.length; i++) {
      var f = rawFaces[i];
      var screenPts = [];
      var sumDepth = 0;
      var ok = true;
      for (var k = 0; k < f.pts.length; k++) {
        var p = project(f.pts[k][0], f.pts[k][1], f.pts[k][2], w, h);
        if (!p) { ok = false; break; }
        screenPts.push(p);
        sumDepth += p.depth;
      }
      if (!ok) continue;
      projected.push({
        screenPts: screenPts,
        avgDepth: sumDepth / screenPts.length,
        fill: f.fill,
        stroke: f.stroke
      });
    }
    projected.sort(function (a, b) { return b.avgDepth - a.avgDepth; });

    for (var j = 0; j < projected.length; j++) {
      var pf = projected[j];
      ctx.beginPath();
      ctx.moveTo(pf.screenPts[0].x, pf.screenPts[0].y);
      for (var m = 1; m < pf.screenPts.length; m++) {
        ctx.lineTo(pf.screenPts[m].x, pf.screenPts[m].y);
      }
      ctx.closePath();
      ctx.fillStyle = pf.fill;
      ctx.fill();
      if (pf.stroke) {
        ctx.strokeStyle = pf.stroke;
        ctx.lineWidth = 1;
        ctx.stroke();
      }
    }

    // Draw dashed 3D Shuttle Route
    ctx.save();
    ctx.setLineDash([6, 6]);
    ctx.lineDashOffset = -state.t * 20;
    ctx.beginPath();
    var firstMoved = false;
    for (var r = 0; r < ROUTE_PTS.length; r++) {
      var rp = project(ROUTE_PTS[r][0], ROUTE_PTS[r][1], ROUTE_PTS[r][2], w, h);
      if (!rp) continue;
      if (!firstMoved) { ctx.moveTo(rp.x, rp.y); firstMoved = true; }
      else ctx.lineTo(rp.x, rp.y);
    }
    ctx.strokeStyle = "rgba(254, 240, 138, 0.75)";
    ctx.lineWidth = 2.2;
    ctx.stroke();
    ctx.restore();

    // Animated Shuttle Orb along route
    var segProg = (state.t * 0.28) % (ROUTE_PTS.length - 1);
    var segIdx = Math.floor(segProg);
    var segFrac = segProg - segIdx;
    var pA = ROUTE_PTS[segIdx];
    var pB = ROUTE_PTS[Math.min(segIdx + 1, ROUTE_PTS.length - 1)];
    var sx = lerp(pA[0], pB[0], segFrac);
    var sy = lerp(pA[1], pB[1], segFrac) + 3;
    var sz = lerp(pA[2], pB[2], segFrac);
    var shuttleScr = project(sx, sy, sz, w, h);
    if (shuttleScr) {
      ctx.beginPath();
      ctx.arc(shuttleScr.x, shuttleScr.y, 4.5, 0, Math.PI * 2);
      ctx.fillStyle = "#ffffff";
      ctx.fill();
      ctx.strokeStyle = "#f59e0b";
      ctx.lineWidth = 2;
      ctx.stroke();
    }

    // Project & draw interactive 3D Pins back-to-front
    var pinProj = [];
    for (var q = 0; q < LANDMARKS.length; q++) {
      var lm = LANDMARKS[q];
      var baseP = project(lm.x, lm.y - 10, lm.z, w, h);
      var tipP = project(lm.x, lm.y + 26 + Math.sin(state.t * 3 + q) * 3, lm.z, w, h);
      if (!baseP || !tipP) continue;
      pinProj.push({ lm: lm, base: baseP, tip: tipP });
    }
    pinProj.sort(function (a, b) { return b.tip.depth - a.tip.depth; });

    state.pinHits = [];
    for (var n = 0; n < pinProj.length; n++) {
      var item = pinProj[n];
      var isSel = item.lm.id === state.selectedId;
      // Stem
      ctx.beginPath();
      ctx.moveTo(item.base.x, item.base.y);
      ctx.lineTo(item.tip.x, item.tip.y);
      ctx.strokeStyle = isSel ? "#fef08a" : "rgba(255,255,255,0.8)";
      ctx.lineWidth = isSel ? 2.6 : 1.6;
      ctx.stroke();

      // Beacon orb
      var rad = isSel ? 10 : 7;
      ctx.beginPath();
      ctx.arc(item.tip.x, item.tip.y, rad + (isSel ? 5 : 2), 0, Math.PI * 2);
      ctx.fillStyle = isSel ? "rgba(251, 191, 36, 0.32)" : "rgba(200, 30, 106, 0.22)";
      ctx.fill();

      ctx.beginPath();
      ctx.arc(item.tip.x, item.tip.y, rad, 0, Math.PI * 2);
      ctx.fillStyle = item.lm.color;
      ctx.fill();
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 2;
      ctx.stroke();

      // Pill Label
      ctx.font = "700 11.5px 'Plus Jakarta Sans', sans-serif";
      var tw = ctx.measureText(item.lm.shortName).width;
      var px = item.tip.x - tw * 0.5 - 8;
      var py = item.tip.y - rad - 24;
      var pw = tw + 16;
      var ph = 20;
      ctx.fillStyle = isSel ? "#ffffff" : "rgba(18, 8, 32, 0.84)";
      ctx.beginPath();
      if (ctx.roundRect) {
        ctx.roundRect(px, py, pw, ph, 10);
      } else {
        ctx.rect(px, py, pw, ph);
      }
      ctx.fill();
      if (isSel) {
        ctx.strokeStyle = "#f59e0b";
        ctx.lineWidth = 1.6;
        ctx.stroke();
      }
      ctx.fillStyle = isSel ? "#4d0f2e" : "#ffffff";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(item.lm.shortName, item.tip.x, py + ph * 0.5 + 0.5);

      state.pinHits.push({ lm: item.lm, x: item.tip.x, y: item.tip.y });
    }

    requestAnimationFrame(render);
  }

  function updateInfoCard(lm) {
    var titleEl = document.getElementById("map3d-info-title");
    var tagEl = document.getElementById("map3d-info-tag");
    var descEl = document.getElementById("map3d-info-desc");
    var shEl = document.getElementById("map3d-info-shuttle");
    var linkEl = document.getElementById("map3d-gmaps-link");
    if (titleEl) titleEl.textContent = lm.name;
    if (tagEl) tagEl.textContent = lm.tag;
    if (descEl) descEl.textContent = lm.desc;
    if (shEl) shEl.textContent = lm.shuttle;
    if (linkEl) linkEl.href = lm.gmapsUrl;

    document.querySelectorAll(".map3d-chip[data-lm-id]").forEach(function (b) {
      b.classList.toggle("active", b.getAttribute("data-lm-id") === lm.id);
    });
  }

  window.udaanMap3DFlyTo = function (id) {
    var lm = LANDMARKS.find(function (l) { return l.id === id; }) || LANDMARKS[0];
    state.selectedId = lm.id;
    target.yaw = lm.yaw;
    target.pitch = lm.pitch;
    target.zoom = lm.zoom;
    target.tx = lm.x * 0.55;
    target.tz = lm.z * 0.55;
    updateInfoCard(lm);
  };

  window.udaanMap3DZoom = function (delta) {
    target.zoom = Math.max(0.68, Math.min(1.8, target.zoom + delta));
  };

  window.udaanMap3DReset = function () {
    state.selectedId = "hub";
    target.yaw = 0.56;
    target.pitch = 0.55;
    target.zoom = 1.0;
    target.tx = 0;
    target.tz = 10;
    updateInfoCard(LANDMARKS[0]);
  };

  window.udaanMap3DMode = function (mode, btnEl) {
    state.mode = mode === "night" ? "night" : "sunset";
    document.querySelectorAll(".map3d-mode-btn[data-mode]").forEach(function (b) {
      b.classList.toggle("active", b.getAttribute("data-mode") === state.mode);
    });
  };

  canvas.addEventListener("pointerdown", function (e) {
    state.dragging = true;
    state.lastX = e.clientX;
    state.lastY = e.clientY;
    state.movedDist = 0;
    if (canvas.setPointerCapture) canvas.setPointerCapture(e.pointerId);
  });

  canvas.addEventListener("pointermove", function (e) {
    if (!state.dragging) return;
    var dx = e.clientX - state.lastX;
    var dy = e.clientY - state.lastY;
    state.lastX = e.clientX;
    state.lastY = e.clientY;
    state.movedDist += Math.abs(dx) + Math.abs(dy);
    target.yaw -= dx * 0.009;
    target.pitch = Math.max(0.22, Math.min(1.05, target.pitch + dy * 0.007));
  });

  function endDrag(e) {
    if (!state.dragging) return;
    state.dragging = false;
    if (state.movedDist < 8) {
      var rect = canvas.getBoundingClientRect();
      var cx = e.clientX - rect.left;
      var cy = e.clientY - rect.top;
      for (var i = state.pinHits.length - 1; i >= 0; i--) {
        var hit = state.pinHits[i];
        var d = Math.hypot(hit.x - cx, (hit.y - 10) - cy);
        if (d < 34) {
          window.udaanMap3DFlyTo(hit.lm.id);
          break;
        }
      }
    }
  }

  canvas.addEventListener("pointerup", endDrag);
  canvas.addEventListener("pointercancel", function () { state.dragging = false; });

  window.addEventListener("resize", resizeCanvas);
  resizeCanvas();
  updateInfoCard(LANDMARKS[0]);
  requestAnimationFrame(render);
})();
