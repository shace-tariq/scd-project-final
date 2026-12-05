# 0008 Run the cluster on minikube with Calico on a Windows laptop

- **Status:** Accepted
- **Context:** The whole system must run on Kubernetes with a NetworkPolicy that is enforced, on hardware we own (one Windows x64 laptop). The brief warns that some local setups do not enforce NetworkPolicy.
- **Options:** (1) Docker Desktop's built-in Kubernetes; (2) kind; (3) minikube with the Docker driver and `--cni=calico`; (4) a cloud cluster.
- **Decision:** (3), with 6 GB and 4 CPUs, addons `ingress` and `metrics-server`. Jenkins runs in Docker on the minikube network (`jenkins/start-jenkins.ps1`) with the kubeconfig as a credential. Images go to Docker Hub.
- **Why:** Calico enforces NetworkPolicy (Docker Desktop's default CNI does not), and `scripts/test_netpol.sh` proves it. minikube gives the ingress and metrics-server addons we need for the Ingress and HPA with one command each. A cloud cluster costs money and the brief allows a local one.
- **Cost:** `minikube tunnel` is unreliable on Windows, so we added `scripts/port_forward.sh` (self-restarting `kubectl port-forward`). Windows Git turned shell scripts into CRLF and broke images, fixed with `.gitattributes`. 6 GB leaves no room for the optional model server alongside everything else.
- **AI use:** Drafted by AI; the setup was tested by us on the laptop and the Windows fixes came from what failed there.
