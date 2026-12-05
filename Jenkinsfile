// CD pipeline (Guide Section 12): test -> build -> scan -> push -> deploy -> smoke test -> eval gate.
// Runs on Jenkins in Docker Desktop (jenkins/start-jenkins.ps1) next to minikube.
// Credentials: 'dockerhub' (username + access token).
pipeline {
  agent any
  options { timestamps(); timeout(time: 120, unit: 'MINUTES'); disableConcurrentBuilds() }
  triggers { cron(env.BRANCH_NAME == 'main' ? 'H 1 * * *' : '') }   // nightly full evaluation on main
  environment {
    REGISTRY = 'docker.io/shacetariqqureshi'
    IMAGES = 'gateway orchestrator scouts tools kb analyst ideation validators scorer verdict critic agentops ingestion evaluation ui'
  }
  stages {
    stage('Checkout') {
      steps {
        checkout scm
        script { env.TAG = sh(script: 'git rev-parse --short=12 HEAD', returnStdout: true).trim() }
        echo "Building ${env.TAG}"
      }
    }
    stage('Unit and component tests') {
      steps {
        sh '''
          docker run --rm -v "$WORKSPACE":/src -w /src -e EMBEDDER=hash -e RERANKER=overlap python:3.12.16-slim-trixie \
            sh -c "pip install -q -r requirements-dev.txt && pytest -q --junitxml=reports/pytest.xml"
        '''
      }
      post { always { junit allowEmptyResults: true, testResults: 'reports/pytest.xml' } }
    }
    stage('Build images') {
      steps {
        sh '''
          set -e
          for s in $IMAGES; do
            case $s in ui) f=ui/Dockerfile ;; ingestion|evaluation) f=jobs/$s/Dockerfile ;; *) f=services/$s/Dockerfile ;; esac
            docker build -f $f -t $REGISTRY/scd-$s:$TAG -t $REGISTRY/scd-$s:latest .
          done
        '''
      }
    }
    stage('Scan images') {
      steps {
        sh '''
          set -e
          for s in $IMAGES; do
            docker run --rm -v /var/run/docker.sock:/var/run/docker.sock -v trivy-cache:/root/.cache aquasec/trivy:0.69.3 \
              image --quiet --severity CRITICAL --ignore-unfixed --exit-code 1 $REGISTRY/scd-$s:$TAG
          done
        '''
      }
    }
    stage('Push') {
      when { branch 'main' }
      steps {
        withCredentials([usernamePassword(credentialsId: 'dockerhub', usernameVariable: 'DH_USER', passwordVariable: 'DH_TOKEN')]) {
          sh '''
            echo "$DH_TOKEN" | docker login -u "$DH_USER" --password-stdin
            for s in $IMAGES; do docker push -q $REGISTRY/scd-$s:$TAG; docker push -q $REGISTRY/scd-$s:latest; done
          '''
        }
      }
    }
    stage('Deploy to minikube') {
      when { branch 'main' }
      steps {
        sh 'scripts/deploy.sh $TAG $(kubectl -n idea-validator get job ingest-snapshot >/dev/null 2>&1 || echo --seed)'
      }
    }
    stage('Smoke test') {
      when { branch 'main' }
      steps {
        sh '''
          kubectl -n idea-validator port-forward svc/gateway 18000:8000 >/tmp/pf.log 2>&1 &
          PF=$!; sleep 3
          BASE_URL=http://127.0.0.1:18000 scripts/smoke_test.sh; rc=$?
          kill $PF; exit $rc
        '''
      }
    }
    stage('Network policy check') {
      when { branch 'main' }
      steps { sh 'scripts/test_netpol.sh' }
    }
    stage('Evaluation gate') {
      when { branch 'main' }
      steps {
        script {
          // Nightly (timer) builds run the full labelled set; merges run a stratified subset of 8.
          def nightly = !currentBuild.getBuildCauses('hudson.triggers.TimerTrigger$TimerTriggerCause').isEmpty()
          sh "TAG=${env.TAG} scripts/check_eval.sh ${nightly ? 0 : 8}"
        }
      }
    }
  }
  post {
    failure {
      script {
        if (env.BRANCH_NAME == 'main') {
          sh 'for d in $(kubectl -n idea-validator get deploy -o name); do kubectl -n idea-validator rollout undo $d || true; done'
        }
      }
    }
    always { sh 'docker image prune -f >/dev/null || true' }
  }
}
