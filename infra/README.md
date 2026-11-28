# Infrastructure (Terraform, Google Cloud)

Everything the app needs in Google Cloud is described here as code:

| Resource | Why |
|---|---|
| Artifact Registry repository | stores the Docker images; deletes images older than 30 days, except the 10 newest |
| Service account `offerte-assistent-app` | the app's own identity, with no project roles |
| Cloud Run service | runs the container; public, scales to zero, at most one instance (the rate limits and cost caps are in memory), health probes on `/healthz` |
| Billing budget | e-mail at 50%, 90% and 100% of the monthly budget |
| Workload identity pool + `github-deployer` service account | lets GitHub Actions deploy without a stored key (see below) |
| Log-based metrics, uptime check, alerts, dashboard | monitoring (see below) |

Region `europe-west4` (Eemshaven, the Netherlands): close to the users, and the app and its logs
stay in the EU. The chat text itself goes to Anthropic's API (US) for the AI replies.

**Limits, honestly.** The app's rate limits and day cap live in memory, so they start again after
a restart or after Cloud Run scales to zero (an idle instance is kept at most about 15 minutes,
possibly less; the uptime check every 5 minutes mostly keeps it warm). They stop runaway
use, not a determined abuser. The hard limit is the spend limit in the Anthropic Console, and
the budget alert here only warns. Cloud Run's own request log keeps visitors' IP addresses for
30 days (the `_Default` log bucket), which belongs in the site's privacy statement.

## One-time setup

Needs `gcloud`, `terraform`, a project with billing, and your own login. Creating the budget
needs the Billing Account Administrator (or Costs Manager) role on the billing account, which
you have if you created it.

```bash
gcloud auth login
gcloud config set project <project-id>
gcloud auth application-default login
gcloud services enable serviceusage.googleapis.com cloudresourcemanager.googleapis.com
```

(Terraform enables the other APIs itself, but needs these two to start.)

The Terraform state lives in a versioned bucket, which has to exist before Terraform can use it:

```bash
gcloud storage buckets create gs://<project-id>-tfstate --location=europe-west4 \
  --uniform-bucket-level-access --public-access-prevention
gcloud storage buckets update gs://<project-id>-tfstate --versioning
```

Then, in this folder:

```bash
cp terraform.tfvars.example terraform.tfvars   # fill in project_id and billing_account
terraform init -backend-config="bucket=<project-id>-tfstate"
terraform plan
terraform apply
```

`terraform plan` only shows what would change; `apply` makes the changes after you type `yes`.

## Automatic deployment (GitHub Actions)

`github.tf` links GitHub Actions to Google Cloud without a key (Workload Identity Federation):
GitHub gives each run a short-lived signed token, and Google accepts it only for this repository
(by numeric ID), the `main` branch and a push. The run then acts as the `github-deployer`
service account, which may push to this image repository, deploy this one Cloud Run service,
and act as the app's service account, and nothing else.

Google additionally checks that the token comes from the `ci.yml` workflow and its `production`
environment. In GitHub, limit that environment to `main` (Settings > Environments > production >
Deployment branches and tags > Selected branches: `main`), so GitHub enforces it too.

On every push to `main` that passes the tests, the image scan and the Terraform checks, the
`deploy` job in [`.github/workflows/ci.yml`](../.github/workflows/ci.yml):

1. pushes the exact image that was tested and scanned, and deploys it by digest;
2. starts the new revision **without traffic**, reachable only on its own `candidate` URL;
3. smoke-tests that URL from outside (`/health`, the page, `/api/info`);
4. only then moves all traffic to it. If any step fails, visitors keep the previous version.

To roll back by hand: `gcloud run services update-traffic offerte-assistent --region europe-west4
--to-revisions=<previous-revision>=100` (`gcloud run revisions list` shows the revisions).

## Signing in to Anthropic without a key (live mode)

In live mode the app on Cloud Run calls Claude without an API key. It asks Google's metadata
server for a short-lived identity token of its own service account and trades it at Anthropic
for an access token ([`federation.py`](../src/offerte_assistent/federation.py)). An Anthropic
federation rule allows exactly this service account (matched on its numeric ID and e-mail) to sign
in to one workspace, as a dedicated Anthropic service account.

Setting it up:

1. Anthropic Console > Workload identity > Connect workload > Google Cloud. Fill in the app's
   service account e-mail and unique ID (`terraform output`), the project ID, and only the
   workspace the app should use.
2. Put the IDs the wizard shows in `terraform.tfvars` (`anthropic_federation_rule_id`,
   `anthropic_service_account_id`, `anthropic_organization_id`) with `app_mode = "live"`, then
   `terraform apply`.

None of these IDs is a secret. Keep a monthly spend limit in the Anthropic Console: it is the
hard limit on what the public chat can cost.

## Monitoring

`monitoring.tf` adds a dashboard ("offerte-assistent" under Monitoring > Dashboards; `terraform
output dashboard_url`) and e-mail alerts to `alert_email`:

| Alert | Fires when |
|---|---|
| is down | `/health` fails from at least two of three regions (checked every 5 minutes) |
| server errors | more than 3 responses with status 5xx in 5 minutes |
| falls back to the questionnaire | more than 3 conversations switch to it in 15 minutes (Claude unreachable, circuit open, cost cap) |
| unusual AI usage | more than 60 Claude calls in an hour |
| logged an error | any log line with severity ERROR from the app or uvicorn (at most one e-mail an hour) |

The metrics are counted from the app's JSON log lines (log-based metrics), so the app needed no
changes. On the very first apply, an alert can fail with "metric not found" because a new
log-based metric takes a minute to become available; run `terraform apply` again.

## Deploying the app by hand

Terraform creates the service with a placeholder image. A deployment sets the real image, and
Terraform ignores the image afterwards, so an `apply` never rolls the app back.

```bash
REPO=$(terraform output -raw image_repository)
gcloud auth configure-docker europe-west4-docker.pkg.dev
docker build --platform linux/amd64 -t $REPO/app:manual-1 ..
docker push $REPO/app:manual-1
gcloud run services update offerte-assistent --region europe-west4 --image $REPO/app:manual-1
```

## Removing everything

`terraform destroy` refuses while `deletion_protection = true` on the Cloud Run service: set it
to `false`, run `terraform apply`, then `terraform destroy`.
