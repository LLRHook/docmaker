(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const { files, links, omitted } = JSON.parse($("data").textContent);
  const pageSize = 12;
  const format = (n) => n.toLocaleString("en-US");
  const count = (n, word) => format(n) + " " + word + (n === 1 ? "" : "s");
  const incoming = files.map(() => []);
  const outgoing = files.map(() => []);
  let ambiguous = 0;
  let unmatched = 0;

  for (const link of links) {
    incoming[link.to].push(link);
    outgoing[link.from].push(link);
  }
  const order = files.map((file, id) => {
    const split = file.path.lastIndexOf("/");
    file.label = file.path.slice(split + 1);
    file.parent = split < 0 ? "Project root" : file.path.slice(0, split);
    file.search = [file.path, ...file.names].join("\n").normalize("NFC").toLowerCase();
    ambiguous += file.ambiguous;
    unmatched += file.unmatched;
    return id;
  });
  order.sort((a, b) => incoming[b].length - incoming[a].length || a - b);
  let selected = order[0];
  let matching = order;
  let filePage = 0;
  let linkPage = 0;
  let reverse = true;
  let visit;
  let visible;
  const history = [];

  function element(tag, text, style) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (style) node.className = style;
    return node;
  }

  // One predecessor per file is enough to explain a shortest route. Enumerating
  // every complete route would be exponential even on some small import graphs.
  function walk(start, reverse, direct) {
    const edges = reverse ? incoming : outgoing;
    const seen = new Map([[start, { depth: 0 }]]);
    const queue = [start];
    for (let i = 0; i < queue.length; i++) {
      const parent = queue[i];
      const depth = seen.get(parent).depth + 1;
      if (direct && depth > 1) break;
      for (const edge of edges[parent]) {
        const id = reverse ? edge.from : edge.to;
        if (seen.has(id)) continue;
        seen.set(id, { parent, edge, depth });
        queue.push(id);
      }
    }
    return { seen, items: queue.slice(1), direct: edges[start].length };
  }

  function paginate(prefix, page, size, before, after) {
    const total = Math.ceil(size / pageSize);
    $(prefix + "pager").hidden = total <= 1;
    $(prefix + "page").textContent = format(page + 1) + " / " + format(total);
    $(before).disabled = page === 0;
    $(after).disabled = page + 1 >= total;
  }

  function pick(id, remember = true) {
    if (id !== selected && remember) history.push(selected);
    selected = id;
    $("browse").setAttribute("aria-expanded", "false");
    if (!matching.includes(id)) {
      $("search").value = "";
      matching = order;
    }
    filePage = Math.floor(matching.indexOf(id) / pageSize);
    renderFiles();
    $("back").hidden = !history.length;
    const file = files[id];
    $("lang").textContent = file.language + " / selected file";
    $("trace").textContent = file.label;
    $("path").textContent = file.path;
    const shown = file.names.slice(0, 4).join(", ");
    const extra = file.names.length - 4;
    $("symbols").textContent = shown
      ? "Defines " + shown + (extra > 0 ? " and " + format(extra) + " more" : "")
      : "No named class or top-level function recorded";
    $("gaps").textContent =
      "In this file, " +
      format(file.ambiguous) +
      " imports have multiple matches and " +
      format(file.unmatched) +
      " have no exact local match.";
    refresh();
    if (remember || history.length) $("trace").focus({ preventScroll: true });
    if (remember && window.matchMedia("(max-width: 840px)").matches) {
      $("trace").scrollIntoView({ block: "start" });
    }
  }

  function renderFiles() {
    const first = filePage * pageSize;
    $("files").replaceChildren();
    $("files").scrollTop = 0;
    $("found").textContent = $("search").value.trim()
      ? format(matching.length) + (matching.length === 1 ? " match" : " matches")
      : "Most imported first";
    $("nofiles").hidden = matching.length > 0;
    for (const id of matching.slice(first, first + pageSize)) {
      const file = files[id];
      const button = element("button");
      button.title = file.path;
      button.setAttribute("aria-current", String(id === selected));
      button.append(
        element("strong", file.label),
        element("small", file.parent),
        element("b", format(incoming[id].length)),
      );
      button.append(
        element("span", incoming[id].length === 1 ? " importer" : " importers", "visually-hidden"),
      );
      button.onclick = () => pick(id);
      const li = element("li");
      li.append(button);
      $("files").append(li);
    }
    paginate("file", filePage, matching.length, "earlier", "later");
  }

  function search() {
    const words = $("search").value.normalize("NFC").trim().toLowerCase().split(/\s+/);
    matching = words[0]
      ? order.filter((id) => words.every((word) => files[id].search.includes(word)))
      : order;
    filePage = 0;
    renderFiles();
  }

  function statement(link) {
    return (
      "imports " +
      link.name +
      (link.line ? " on line " + link.line : "") +
      (link.count > 1 ? " and " + format(link.count - 1) + " more" : "")
    );
  }

  function route(target, container) {
    const chain = [];
    for (let id = target; id !== selected;) {
      const step = visit.seen.get(id);
      chain.push(step.edge);
      id = step.parent;
    }
    if (!reverse) chain.reverse();
    const list = element("ol");
    list.setAttribute("aria-label", "One shortest import path");
    // Long paths remain readable without thousands of DOM nodes.
    let offset = 0;
    const group = 20;
    const controls = element("div", undefined, "pager");
    const before = element("button", "Earlier steps");
    const after = element("button", "Later steps");
    const range = element("span");
    range.setAttribute("role", "status");
    controls.append(before, range, after);
    function part() {
      const end = Math.min(offset + group, chain.length);
      list.replaceChildren();
      for (const edge of chain.slice(offset, end)) {
        const item = element("li", files[edge.from].path);
        item.append(element("small", statement(edge)));
        list.append(item);
      }
      list.append(element("li", files[chain[end - 1].to].path));
      range.textContent = format(offset + 1) + "–" + format(end) + " of " + format(chain.length);
      before.disabled = offset === 0;
      after.disabled = end === chain.length;
    }
    before.onclick = () => {
      offset -= group;
      part();
      if (before.disabled) after.focus();
    };
    after.onclick = () => {
      offset += group;
      part();
      if (after.disabled) before.focus();
    };
    part();
    if (chain.length > group) container.append(controls);
    const jump = element("button", "Trace " + files[target].label + " →");
    jump.onclick = () => pick(target);
    container.append(list, jump);
  }

  function filterRows() {
    const words = $("within").value.normalize("NFC").trim().toLowerCase().split(/\s+/);
    visible = words[0]
      ? visit.items.filter((id) => words.every((word) => files[id].search.includes(word)))
      : visit.items;
    $("shown").textContent = words[0]
      ? (visible.length ? count(visible.length, "result") + " shown." : "No results match.") +
        " The saved review includes all " +
        format(visit.items.length) +
        " files."
      : "";
    linkPage = 0;
    rows();
  }

  function rows() {
    const offset = linkPage * pageSize;
    const container = $("rows");
    container.replaceChildren();
    for (const id of visible.slice(offset, offset + pageSize)) {
      const { depth, parent } = visit.seen.get(id);
      const file = files[id];
      const row = element("details", undefined, "row");
      const summary = element("summary");
      const badge = element("span", format(depth), depth === 1 ? "badge near" : "badge");
      badge.setAttribute("aria-label", count(depth, "step"));
      const text = element("span");
      const sub = depth === 1 ? file.parent : "via " + files[parent].label;
      text.append(element("strong", file.label), element("small", sub));
      summary.append(badge, text, element("span", "Path", "more"));
      const body = element("div", undefined, "route");
      row.append(summary, body);
      row.ontoggle = () => {
        if (row.open && !body.hasChildNodes() && row.isConnected) route(id, body);
      };
      container.append(row);
    }
    const first = container.firstElementChild;
    if (first) first.open = true;
    paginate("link", linkPage, visible.length, "prev", "next");
  }

  function drawMap() {
    const map = $("network");
    const ns = "http://www.w3.org/2000/svg";
    map.replaceChildren();
    $("map").hidden = true;
    if (visit.items.length < 1 || visit.items.length > 24) return;
    const columns = [[selected]];
    for (const id of visit.items) {
      const { depth } = visit.seen.get(id);
      if (depth > 6) return;
      const group = (columns[depth] ??= []);
      group.push(id);
      if (group.length > 7) return;
    }
    function mark(tag, attrs) {
      const el = document.createElementNS(ns, tag);
      for (const [k, value] of Object.entries(attrs)) el.setAttribute(k, value);
      map.append(el);
    }
    const positions = new Map();
    columns.forEach((group, depth) => {
      const space = Math.min(26, 92 / Math.max(1, group.length - 1));
      group.forEach((id, i) => {
        const x = 15 + (depth * 210) / (columns.length - 1);
        const y = 58 + (i - (group.length - 1) / 2) * space;
        positions.set(id, [x, y]);
        if (id === selected) return;
        const [px, py] = positions.get(visit.seen.get(id).parent);
        const cx = (px + x) / 2;
        mark("path", { d: ["M", px, py, "C", cx, py, cx, y, x, y].join(" ") });
      });
    });
    mark("circle", { cx: 15, cy: 58, r: 12, class: "ring" });
    for (const [id, [cx, cy]] of positions) {
      const { depth } = visit.seen.get(id);
      mark("circle", {
        cx,
        cy,
        r: depth ? 4.9 : 7,
        class: !depth ? "origin" : depth === 1 ? "direct-node" : "",
      });
    }
    $("map").hidden = false;
  }

  function refresh() {
    $("saved").textContent = "";
    $("used").setAttribute("aria-pressed", String(reverse));
    $("uses").setAttribute("aria-pressed", String(!reverse));
    const direct = $("direct").checked;
    visit = walk(selected, reverse, direct);
    linkPage = 0;
    drawMap();
    const n = visit.items.length;
    const what = reverse ? " to review" : " imported";
    $("result").textContent = n
      ? count(n, "file") + what
      : "No matching " + (reverse ? "importers" : "imports");
    if (n) {
      $("intro").textContent = direct
        ? "Showing only direct matches. Open a path to see the import statement."
        : format(visit.direct) +
          " direct · " +
          format(n - visit.direct) +
          " indirect. Numbers show the shortest distance in import steps.";
    } else {
      $("intro").textContent =
        "Other uses may be missing from this snapshot. Try the other direction or check the matching rules below.";
    }
    $("refine").hidden = n < 6;
    $("within").value = "";
    filterRows();
  }

  function turn(page) {
    linkPage = page;
    rows();
    $("result").scrollIntoView({ block: "nearest" });
    const first = $("rows").querySelector("summary");
    if (first) first.focus({ preventScroll: true });
  }

  function save() {
    const lines = ["Selected file   " + files[selected].path, ""];
    for (const id of visit.items) {
      const { depth, edge } = visit.seen.get(id);
      lines.push(count(depth, "step") + "   " + files[id].path);
      lines.push(
        "  " + files[edge.from].path + " " + statement(edge) + " from " + files[edge.to].path,
      );
    }
    const block = lines.join("\n");
    let size = 3;
    for (const match of block.matchAll(/~+/g)) size = Math.max(size, match[0].length + 1);
    const fence = "~".repeat(size);
    const heading = reverse ? "Files that use this source" : "Sources imported by this file";
    const scope = $("direct").checked ? "Direct only" : "Direct and indirect";
    const md = [
      "# " + heading,
      "",
      scope + " · " + count(visit.items.length, "file"),
      "",
      "One step toward the selected file is listed for each result. Follow the named files to recover the path.",
      "Only exact, unambiguous imports in the last snapshot are included. Other uses can be missing.",
      "",
      fence + "text",
      block,
      fence,
      "",
    ].join("\n");
    const url = URL.createObjectURL(new Blob([md], { type: "text/markdown;charset=utf-8" }));
    const a = element("a");
    a.download = "import-review.md";
    a.href = url;
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
    $("saved").textContent = "Review prepared · " + count(visit.items.length, "file");
  }

  $("browse").onclick = () => {
    const opened = $("browse").getAttribute("aria-expanded") === "true";
    $("browse").setAttribute("aria-expanded", String(!opened));
    if (!opened) $("search").focus();
  };
  $("search").oninput = search;
  $("within").oninput = filterRows;
  $("reset").onclick = () => {
    $("search").value = "";
    search();
    $("search").focus();
  };
  $("earlier").onclick = () => {
    filePage--;
    renderFiles();
    $("files").querySelector("button").focus();
  };
  $("later").onclick = () => {
    filePage++;
    renderFiles();
    $("files").querySelector("button").focus();
  };
  $("prev").onclick = () => turn(linkPage - 1);
  $("next").onclick = () => turn(linkPage + 1);
  $("direct").onchange = refresh;
  $("used").onclick = () => {
    reverse = true;
    refresh();
  };
  $("uses").onclick = () => {
    reverse = false;
    refresh();
  };
  $("back").onclick = () => {
    pick(history.pop(), false);
    $("trace").focus();
  };
  $("save").onclick = save;
  $("count").textContent = format(files.length);
  $("counts").textContent =
    count(files.length, "parsed source") +
    " · " +
    count(links.length, "file connection") +
    ". " +
    format(omitted) +
    " cached files without symbols were left out. " +
    format(ambiguous) +
    " ambiguous and " +
    format(unmatched) +
    " unmatched imports were skipped.";
  pick(selected, false);
})();
