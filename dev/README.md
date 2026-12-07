# dev

Developer harness for the 8xB300 subnet repositories.

```
./bootstrap.sh                 # create /workspace/.venv and install every repo in editable mode (dependency order)
make test                      # run every repository's test-suite
```

## Bare-metal VM test (`dev/vmtest/`)

`vmtest/run_vm_test.py` is the single-box version of the production path: marketplace, host-agent in **real** mode (libvirt/KVM,
VFIO passthrough, NAT port forwarding), miner bootstrap, validator with the SSH runner, tenant journey. Prepare the host with
`racksdock-node/host-image/scripts/setup-host.sh`, build the images with `vmtest/build-images.sh verify ubuntu24.04`, run as root.
The profile comes from `/etc/racksdock/host-agent.env` (`PROFILE=b300x8` on a B300 node).
