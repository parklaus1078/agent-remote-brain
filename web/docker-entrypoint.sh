#!/bin/sh
# Mode branch for the viewer container — see web/Dockerfile.
set -e

if [ "$BRAIN_ENV" = "dev" ]; then
  exec npx vite --host 0.0.0.0 --port 3000
fi

# static (stg/prd): build fresh at start (the bind mount may carry newer source
# than the image), serve the build. /tmp keeps dist out of the host mount.
npx vite build --outDir /tmp/dist
exec npx vite preview --host 0.0.0.0 --port 3000 --outDir /tmp/dist
