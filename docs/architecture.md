# Runtime boundaries

```mermaid
flowchart LR
  Update --> StaticReader --> PrivateReports
  SyntheticState --> HostSDK --> HelloWorld
  Clang --> LinuxProbe --> QEMUUser
  Clang --> UARTProbe --> QEMUVirt
```

simulation.vehicle.model.drive provides ordered immutable State values
(ignition, speed_kmh, rpm). sdk.host.replay calls render(State) once per
sample and returns strings. Only trusted local demos may execute in-process.
The host SDK has no BMW binding. The UART is QEMU hardware. No production
HAL, transport, mod isolation or guest SDK exists.
