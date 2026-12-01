"""Build the registry after loading the independent runtime implementations."""
from . import NEON3_CLIENTS, ALL_CM_VERSIONS, VERSIONS
from .runtime import MemoryRuntime
from .cm_runtime import CompareRuntime
from client.Q4_neon.runtime import NeonRuntime
from client.Q4_neon3_base.runtime import Neon3Runtime
from client.Q4_neon2.runtime import Neon2Runtime
from client.Q4_neon4.runtime import Neon4Runtime
from client.Q4_neon5.runtime import Neon5Runtime
from client.Q4_neon7.runtime import Neon7Runtime
from client.Q4_neon6_harness2.runtime import ClientHarness2Runtime
from client.Q4_neon6_harness3.runtime import ClientHarness3Runtime
from client.Q4_neon6_harness4.runtime import ClientHarness4Runtime
from client.Q4_neon6_harness5.runtime import ClientHarness5Runtime
from client.Q4_neon6_harness.runtime import ClientHarnessRuntime
from client.Q4_neon6.runtime import Neon6Runtime

RUNTIMES = {v: MemoryRuntime(v) for v in VERSIONS}
RUNTIMES.update({v: CompareRuntime(v) for v in ALL_CM_VERSIONS if v not in ('cm', 'Q4_neon', 'Q4_neon2', 'Q4_neon4', 'Q4_neon5', 'Q4_neon6', 'Q4_neon6_harness', 'Q4_neon7', 'Q4_neon6_harness2', 'Q4_neon6_harness3', 'Q4_neon6_harness4', 'Q4_neon6_harness5', *NEON3_CLIENTS)})
RUNTIMES['Q4_neon'] = NeonRuntime()
RUNTIMES['Q4_neon2'] = Neon2Runtime()
RUNTIMES.update({v: Neon3Runtime(v) for v in NEON3_CLIENTS})
RUNTIMES['Q4_neon4'] = Neon4Runtime()
RUNTIMES['Q4_neon5'] = Neon5Runtime()
RUNTIMES['Q4_neon6'] = Neon6Runtime()
RUNTIMES['Q4_neon6_harness'] = ClientHarnessRuntime()
RUNTIMES['Q4_neon7'] = Neon7Runtime()
RUNTIMES['Q4_neon6_harness2'] = ClientHarness2Runtime()
RUNTIMES['Q4_neon6_harness3'] = ClientHarness3Runtime()
RUNTIMES['Q4_neon6_harness4'] = ClientHarness4Runtime()
RUNTIMES['Q4_neon6_harness5'] = ClientHarness5Runtime()
