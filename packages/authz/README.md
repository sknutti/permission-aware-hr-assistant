# authz

The OpenFGA side of the HR assistant: the synthetic org and document ACLs as relationship
tuples for the model in `src/authz/model.fga`, a loader, and a check that OpenFGA agrees
with the access oracle (`hr_synth.oracle.allowed`) on every employee x document pair.

```sh
podman run -p 8080:8080 openfga/openfga run          # in-memory store
uv run authz agree                                   # exits 1 on any disagreement
uv run authz reconcile --dry-run                     # report drift in `hr-assistant`; exits 1 on any
uv run authz reconcile                               # fix it: model, then deletes, then writes
```

After editing the model, recompile it and run its own tests (no server needed):

```sh
cd packages/authz/src/authz
fga model transform --file model.fga > model.json
fga model test --tests model.fga.yaml
```
