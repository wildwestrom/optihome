# 01: Nix Flake, `uv` Workspace, and Launching Streamlit Shell

**What to build:** Set up the project's NixOS development shell (based on the Python `devenv` template, providing Python, `uv`, `sqlite`, `stdenv.cc.cc.lib`, and `elan` for Lean 4 / `lake`) and a single root `uv` workspace that unites the existing housing/TravelTime data layer with a new OptiHome application package. Boot a minimal Streamlit application rendering an empty `streamlit-folium` map that cleanly imports both the housing database reader and the TravelTime client.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] Entering the Nix flake dev shell provides Python, `uv`, SQLite, `stdenv.cc.cc.lib`, and `elan` (`lake --version` succeeds).
- [ ] A single root `uv` workspace resolves dependencies for both the existing data layer and the OptiHome app package from one lockfile and virtual environment.
- [ ] Launching the Streamlit app renders an interactive `streamlit-folium` map without errors and can import the housing database and TravelTime client.
- [ ] Map rendering is isolated behind a thin UI module boundary.
