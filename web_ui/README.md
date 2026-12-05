# Sparky web UI

This folder holds the Sparky web interface, a React app built with Create React App (React 19, MUI 7, TanStack Query).

```bash
npm install
REACT_APP_API_URL=http://localhost:8000 npm start        # dev server on http://localhost:3000
CI=true npm test -- --watchAll=false                      # tests
npm run build                                             # production build in build/
```

`REACT_APP_API_URL` is the address of the Sparky API as your browser sees it. The API must allow the UI's origin in `API_CORS_ORIGINS` (the default allows `http://localhost:3000`). There is no `lint` script.

To serve a production build from the API, run `make build-ui` and `make deploy-ui` in the repository root.

Documentation: <https://thed1360.github.io/sparky/>. For developers:

- [Web UI architecture](../docs/development/web-ui-architecture.md)
- [Web UI server state](../docs/development/web-ui-server-state.md)
- [Design system](../docs/development/design-system.md)
- [Brain page internals](../docs/development/brain-internals.md)

The files in `docs/` here are one-line pointers to the new pages, kept because code comments refer to them.
