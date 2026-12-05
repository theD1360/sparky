# Brain page

`/brain` is an interactive 3D map of everything Sparky knows (knowledge, what it knows about you, what it
knows about itself). It lives inside the app shell like `/tasks` (sidebar entry "Brain", chat socket stays
connected so `knowledge` resource events refresh it).

| Piece | File |
|---|---|
| Page (lazy chunk, `React.lazy` in `App.js`) | `src/pages/Brain.js` |
| 3D scene (three.js + `react-force-graph-3d`) | `src/components/brain/BrainGraph3D.js` |
| Controls, legend, detail panel, list view, states | `src/components/brain/` |
| Pure data shaping, filters, search, colours | `src/utils/brain.js` |
| Queries / mutation | `src/query/hooks/useBrain.js`, keys `qk.brain*` |
| API | `fetchBrainGraph`, `fetchBrainNode`, `deleteBrainNode` in `src/services/api.js` |

Notes
- Endpoints: `GET /api/brain/graph`, `GET /api/brain/node/{id}`, `DELETE /api/brain/node/{id}`.
- Colours come from `--sp-brain-domain|persona|self` (see DESIGN_SYSTEM.md), read at runtime and re-read on
  theme change; a shade per type is derived from them. Never hard-code colours here.
- Node and link text from the API is untrusted: it is rendered as text only (the library's HTML tooltips are
  switched off), and only http/https source links are made.
- The list view is the accessible version of the map and the fallback when WebGL is unavailable.
- Filters persist in `localStorage` (`sparky_brain_filters`). Jest never loads three.js: tests mock
  `BrainGraph3D`.

Camera and rendering (pure math in `src/utils/brain.js`, unit-tested without WebGL)
- Fly-to (search Enter, node or neighbour click) frames the node with its direct neighbours: the distance comes
  from their bounding sphere and the camera FOV, clamped to at least 8 node radii and at most 300, and the look-at
  is shifted so the node sits in the area the detail panel leaves free (372px on the right; 40% of the height at
  the bottom on narrow screens).
- "Reset view" and the first frame fit the visible (filtered) nodes so the cloud fills about 70% of the canvas.
  The view is re-fitted after filters change the visible set by more than 25%, once the layout has cooled, and
  never while the user is touching the camera, within 2.5 s of it, or while a node is selected.
- Labels: the 12 heaviest visible nodes are always labelled, plus the hovered node, the selected node and its
  neighbours (or the search matches). A label is dropped when a higher-priority one is within 90px; labels far
  behind the cloud fade. Sprites use `sizeAttenuation: false` (about 20px tall at any distance), one line, 32
  characters with an ellipsis, on a translucent plate from the paper token.
- While searching, non-matches go to 28% opacity and links touching a match stay lit.
- Layout: API x/y/z are the initial positions and a weak anchor force keeps them meaningful; moderate bounded
  charge, real edges short and firm, similar links longer and weak; a short warm-up (70 ticks) settles the layout
  before the first paint.
- `reconcileGraph` keeps node objects (positions, velocity) and returns the same graphData when the node and link
  sets are unchanged; `visualVersion` is bumped when a visual field (weight, type, active, label) changed in place,
  which restyles the existing objects. It mutates nodes, so the page calls it from an effect.
- The palette is read in a layout effect and on theme change; an identical re-read keeps the same object, so the
  scene is built once.
- Bundle: the lazy Brain chunk imports MUI and react-query modules that the main chunk also uses, so webpack can no
  longer scope-hoist those into the entry (the main chunk grew about 16 kB gzip, from 534.6 to 550.6, with no
  brain or three.js code in it). three.js itself is in the lazy chunk, which is large because
  `three-render-objects` statically imports `three/webgpu`.
