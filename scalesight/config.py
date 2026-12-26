"""Settings for every run: images, resource limits, seeds and data sizes."""

POSTGRES_IMAGE = "postgres:18.7"
NODE_IMAGE = "node:24.24.0-bookworm"

LABEL = "scalesight"  # every container, network and image this project creates carries LABEL=1
RUN_LABEL = "scalesight.run"

# (CPUs, memory) per container, fixed so results compare across apps.
LIMITS = {"app": (1.0, "2g"), "db": (1.0, "2g"), "loadgen": (1.0, "2g")}

APP_PORT = 3000  # port the app listens on inside its container
DB_USER, DB_PASSWORD, DB_NAME = "app", "app", "app"  # throwaway credentials for the offline database
DB_ADMIN = "postgres"  # ScaleSight's own statistics queries run as this role, so they can be told apart

SEED = 20261226
DATA_SIZES = (1_000, 100_000, 1_000_000)

BUILD_TIMEOUT_S = 1800
READY_TIMEOUT_S = 180
REQUEST_TIMEOUT_S = 60
