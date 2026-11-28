// Guided demo: a small card in the corner that walks through the whole workflow
// on the real screens. "Show me" fills in the form for the step; the step ticks
// off when the app emits the matching event (see emit() in app.js).
(function () {
  let scenario = null; // [GLC trade-in, C300 customer car, X3 customer car, Ghibli customer car]
  let state = { open: true, current: 0, done: [] };
  try { Object.assign(state, JSON.parse(localStorage.getItem("guide") || "{}")); } catch { /* storage blocked */ }
  const save = () => { try { localStorage.setItem("guide", JSON.stringify(state)); } catch { /* storage blocked */ } };

  const findFor = (car, category) => {
    setDealer(1); showTab("find");
    const f = $("#find-form");
    f.reset(); f.vin.value = car.vin; f.category.value = category;
    f.vin.dispatchEvent(new Event("change"));
  };

  const STEPS = [
    { title: "A trade-in arrives", text: "A 2017 Mercedes GLC is traded in. Click Add car.",
      show: () => { setDealer(1); showTab("intake"); const f = $("#vehicle-form"); f.reset(); f.vin.value = scenario[0].vin; f.mileage_km.value = 120000; },
      on: "registered", when: (d) => d.vin === scenario[0].vin },
    { title: "Save its good parts", text: "Tick the water pump (and anything else), then Save.",
      show: async () => {
        setDealer(1); showTab("intake");
        if (!$("#add-parts").innerHTML.trim()) {
          const v = (await api("/api/vehicles")).find((x) => x.vin === scenario[0].vin);
          if (v) showAddParts({ ...v, salvageable_groups: await api(`/api/catalog?make=${encodeURIComponent(v.make)}&model=${encodeURIComponent(v.model)}&year=${v.year}`) });
        }
      },
      on: "part_added" },
    { title: "A car needs a part", text: "A 2019 C300 needs a water pump. Click Find part.",
      show: () => findFor(scenario[1], "water_pump"),
      on: "searched", when: (d) => d.category === "water_pump" && d.matches > 0 },
    { title: "Check and approve", text: "Click Use this part, tick the checks, Approve.",
      show: () => showTab("find"), on: "approved", when: (d) => !d.external },
    { title: "Borrow from a partner", text: "A 2020 BMW X3 needs a transmission. A partner dealer has one. Find it, use it, approve.",
      show: () => findFor(scenario[2], "transmission"), on: "approved", when: (d) => d.external },
    { title: "Partner says yes", text: "You're now the partner dealer. Accept the request in the Inbox.",
      show: () => { setDealer(3); showTab("inbox"); }, on: "trade_accepted" },
    { title: "Nothing fits", text: "A 2016 Maserati needs a headlight. No used one exists, so order new from a supplier.",
      show: () => findFor(scenario[3], "headlight_left"), on: "order_approved" },
    { title: "Its afterlife", text: "The GLC's parts live on in other cars. See where they went, what they recovered, and the kg kept out of the landfill.",
      show: async () => {
        setDealer(1); showTab("intake");
        const v = (await api("/api/vehicles")).find((x) => x.vin === scenario[0].vin);
        if (v) showAfterlife(v.id); else alertBox("Take in the GLC first (step 1).");
      },
      on: "afterlife" },
  ];

  function render() {
    const el = $("#guide");
    if (!scenario) { el.innerHTML = ""; return; }
    if (!state.open) {
      el.innerHTML = `<button class="guide-pill" id="g-open">${state.current ? `Tour · step ${Math.min(state.current + 1, STEPS.length)}/${STEPS.length}` : "Take the 2-minute tour"}</button>`;
      $("#g-open").onclick = () => { state.open = true; save(); render(); };
      return;
    }
    const i = Math.min(state.current, STEPS.length - 1);
    const step = STEPS[i];
    const finished = state.current >= STEPS.length;
    el.innerHTML = `<div class="guide">
      <div class="top"><span>Tour · ${finished ? "finished" : `step ${i + 1} of ${STEPS.length}`}</span>
        <span><button class="link" id="g-restart">Start over</button> · <button class="link" id="g-close">Hide</button></span></div>
      <div class="bar"><i style="width:${(100 * state.done.length) / STEPS.length}%"></i></div>
      ${finished ? `<b class="title">All done</b><p>That's the loop: trade-in, reuse, share, order, afterlife. Start over to run it again on fresh data.</p>` : `
        <b class="title">${step.title}</b><p>${step.text}</p>
        <div class="row"><button class="small" id="g-show">Show me</button>
          <button class="link" id="g-next">${step.manual ? "Finish" : "Skip"}</button></div>`}
    </div>`;
    $("#g-close").onclick = () => { state.open = false; save(); render(); };
    $("#g-restart").onclick = async () => {
      await api("/api/demo/reset", { method: "POST" });
      state = { open: true, current: 0, done: [] }; save();
      $("#add-parts").innerHTML = ""; $("#results").innerHTML = "";
      render(); STEPS[0].show();
    };
    if (!finished) {
      $("#g-show").onclick = () => step.show();
      $("#g-next").onclick = () => complete(state.current);
    }
  }

  function complete(i) {
    if (!state.done.includes(i)) state.done.push(i);
    if (i === state.current) state.current = i + 1;
    save(); render();
  }

  ["registered", "part_added", "searched", "approved", "trade_accepted", "order_approved", "afterlife"].forEach((name) =>
    window.addEventListener(`lz:${name}`, (e) => {
      const step = STEPS[state.current];
      if (step && step.on === name && (!step.when || step.when(e.detail))) complete(state.current);
    }));
  window.addEventListener("lz:reset", () => { state = { open: true, current: 0, done: [] }; save(); render(); });

  api("/api/demo/scenario").then((s) => { scenario = s; render(); }).catch(() => {});
})();
