# DataPort web

```bash
npm install
npm run dev        # http://localhost:5173 (API must be running on :8000)
npm run build      # production build -> dist/
npm run typecheck  # TypeScript checks
```

Structure:
```
src/
  api/          typed client + types mirroring the FastAPI models
  auth/         AuthContext (login, token, /me)
  lib/          spec helpers (column refs, operators per type), formatting
  components/   LoginPage, Workspace, DatasetList, ColumnPicker, FilterEditor,
                TimeAndSort, ReviewPanel (summary, SQL, preview), ChatPanel
```
The frontend never builds SQL. It edits a Query Spec (JSON) and asks the API to compile it.
