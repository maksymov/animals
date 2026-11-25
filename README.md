# Animals

Backend for the Animals game.

## Deployment

Pushes to `main` deploy the contents of `backend/` to `~/animals-backend` on the Google Compute Engine VM.

Required GitHub Actions repository secrets:

- `VM_HOST`: VM external IPv4 address
- `VM_USER`: Linux username on the VM
- `VM_SSH_KEY`: private SSH key for that Linux user

Run `deploy/bootstrap-vm.sh` once on the VM before the first deployment.
