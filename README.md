# Többkomponensű felhőnatív alkalmazás Kubernetes környezetben (`lkt18y`)

## 1. Application overview 

Ez a projekt egy kétrétegű felhőnatív webalkalmazást és egy különálló terhelésgenerátort valósít meg, konténerizál, Kubernetes klaszterbe telepít, majd Helm chartba csomagol. Minden Kubernetes erőforrás a dedikált **`lkt18y`** namespace-ben fut.

Az alkalmazás három fő komponensből áll:
1. **Nginx Frontend (`nginx-frontend`)**: A hivatalos `nginx` Docker image-et futtatja, kiszolgál egy statikus HTML felületet (`index.html`), és reverse proxyként továbbítja a `/api/message`, `/api/info`, `/api/compute` és `/health` kéréseket a Python backend felé Kubernetes Service DNS néven keresztül (`http://python-backend:8080`). Mind a HTML oldal, mind az Nginx konfiguráció ConfigMap-ból kerül becsatolásra.
2. **Python Backend (`python-backend`)**: Flask alapú HTTP API szolgáltatás, amely `APP_MODE=server` módban indul el az `5000`-es porton. Biztosítja a `/api/message` (JSON üzenet), `/api/info` (dinamikus Pod `hostname` és verzió), `/api/compute` (opcionális `seconds` paraméterrel, max. 15 mp-es prímszám-számítás) és `/health` (HTTP 200 readiness/liveness probe) végpontokat. Alapból 2 replikával fut, amelyet HPA skáláz 2 és 5 között.
3. **Python Load Generator (`python-load-generator`)**: Pontosan **ugyanazt a Docker image-et** használja, mint a backend, de `APP_MODE=load-generator` módban. A `load-generator-config` ConfigMap-ból környezeti változókon keresztül (`envFrom`) olvassa be a paramétereit, és párhuzamos HTTP kéréseket küld a `python-backend` Service `/api/compute` végpontjára.

---

## 2. Architecture 

```text
                +------------------------------------------+
                |     Böngésző / HTTP kliens (Külső)       |
                +--------------------+---------------------+
                                     | http://<NODE-IP>:32318
                                     v
                +------------------------------------------+
                |    Service: nginx-frontend (NodePort)    |
                |             80 -> 32318                  |
                +--------------------+---------------------+
                                     |
                                     v
+------------------------+    +------------------------------------------+
| ConfigMap:             |    |     Deployment: nginx-frontend           |
| nginx-config           +--->|     (1 replika, port: 80)                |
| (nginx.conf,           |    |     Reverse proxy + statikus HTML        |
|  index.html)           |    +--------------------+---------------------+
+------------------------+                         |
                                                   | http://python-backend:8080
                                                   | (Kubernetes Service DNS)
                                                   v
+------------------------+    +------------------------------------------+
| ConfigMap:             |    |    Service: python-backend (ClusterIP)   |
| load-generator-config  |    |             8080 -> 5000                 |
+-----------+------------+    +--------------------+---------------------+
            | envFrom                              ^          |
            v                                      |          |
+------------------------+   http://python-backend:8080       |
| Deployment:            |   /api/compute          |          v
| python-load-generator  +-------------------------+   +----------------------------+
| (1 replika,            |                             | Deployment: python-backend |
|  APP_MODE=             |                             | (2-5 replika, port: 5000,  |
|  load-generator)       |                             |  APP_MODE=server)          |
+------------------------+                             +-------------+--------------+
                                                                     ^
                                                                     | CPU alapú skálázás
                                                       +-------------+--------------+
                                                       | HPA: python-hpa            |
                                                       | (min: 2, max: 5, CPU: 50%) |
                                                       +----------------------------+
```

*(Minden erőforrás az `lkt18y` namespace-ben fut.)*

### Komponensek összefoglalása

| Komponens | Docker image | Replikák | Service típus | Portok | CPU (Req / Limit) | Memória (Req / Limit) |
| :--- | :--- | :---: | :--- | :--- | :---: | :---: |
| `nginx-frontend` | `nginx:latest` (hivatalos) | 1 | `NodePort` | `80 -> 32318` | `50m / 250m` | `64Mi / 128Mi` |
| `python-backend` | `zsomborhamburger/python-homework:1.0` | 2 (HPA: 2–5) | `ClusterIP` | `8080 -> 5000` | `100m / 500m` | `128Mi / 256Mi` |
| `python-load-generator` | `zsomborhamburger/python-homework:1.0` | 1 | – | – | `50m / 200m` | `64Mi / 128Mi` |

---

## 3. Docker image creation 

A Python backend és a terhelésgenerátor **egyetlen közös Docker image-et** használ (`python-app/Dockerfile`). Az alap image a hivatalos `python:3.11-slim`, telepíti a `requirements.txt` függőségeit (`flask`, `requests`), bemásolja az `app.py` forráskódot, és az `5000`-es portot nyitja meg. Az üzemmódot az `APP_MODE` környezeti változó határozza meg (`server` vagy `load-generator`).

### Build és feltöltés Docker Hubra

A `python-app/` mappából futtatva:

```bash
# Bejelentkezés Docker Hubra
docker login

# 1.0-s image buildelése és feltöltése
docker build --platform linux/amd64 -t zsomborhamburger/python-homework:1.0 .
docker push zsomborhamburger/python-homework:1.0

# 2.0-s image buildelése és feltöltése (a rolling update kísérlethez)
docker build --platform linux/amd64 -t zsomborhamburger/python-homework:2.0 .
docker push zsomborhamburger/python-homework:2.0
```

![Docker build és push](screenshots/01-docker-push.png)

---

## 4. Kubernetes deployment

A Helm chart elkészítése előtt minden komponenst külön Kubernetes YAML manifestben definiáltam a `k8s/` mappában:
- `k8s/namespace.yaml` – dedikált `lkt18y` namespace
- `k8s/python-deployment.yaml` és `k8s/python-service.yaml` – Python backend Deployment (2 replika, `/health` readiness + liveness probe) és `ClusterIP` Service (`8080 -> 5000`)
- `k8s/nginx-configmap.yaml`, `k8s/nginx-deployment.yaml` és `k8s/nginx-service.yaml` – Nginx ConfigMap (`nginx.conf` + `index.html`), Deployment (1 replika) és `NodePort` Service (`80 -> 32318`)
- `k8s/load-generator-configmap.yaml` és `k8s/load-generator-deployment.yaml` – terhelésgenerátor ConfigMap és Deployment (`APP_MODE=load-generator`, `envFrom`)
- `k8s/python-hpa.yaml` – `autoscaling/v2` HPA manifest (`minReplicas: 2`, `maxReplicas: 5`, CPU target `50%`)

### Telepítés manifestekből

*(A közös távoli klaszter 99%-os CPU request foglaltsága miatt a feladatkiírás által engedélyezett saját Docker Desktop Kubernetes klasztert használtam, telepített Metrics Serverrel.)*

```bash
kubectl apply -f k8s/namespace.yaml
kubectl apply -f k8s/
kubectl get all -n lkt18y
```

A telepítés után a frontend a `http://localhost:32318` címen érhető el. A `/api/info` többszöri hívásával igazoltam, hogy a `ClusterIP` Service több különböző backend Pod (`hostname`) között osztja el a kéréseket.

### Konfiguráció és alkalmazás frissítése
- **Nginx HTML frissítése (8.1):** A `nginx-config` ConfigMap-ban módosítottam az `index.html` címsorát (`- v2`), majd alkalmaztam és újraindítottam az Nginx Deploymentet (`kubectl rollout restart deployment/nginx-frontend -n lkt18y`) — image újraépítés nélkül megjelent a változás.
- **Python alkalmazás rolling update (8.2):** A `/api/message` üzenet és verzió (`2.0`) módosítása után lebuildeltem a `:2.0` image-et, frissítettem a `python-deployment.yaml`-t, és `kubectl rollout status deployment/python-backend -n lkt18y` paranccsal igazoltam a leállás nélküli rolling update-et.

---

## 5. Load generation

A terhelésgenerátor a `python-load-generator` Deploymentben fut (`APP_MODE=load-generator`), és a `python-backend` `ClusterIP` Service DNS nevén (`http://python-backend:8080/api/compute`) keresztül generál párhuzamos HTTP kéréseket `requests` és `concurrent.futures.ThreadPoolExecutor` segítségével.

### Konfigurációs paraméterek (`load-generator-config` ConfigMap)

| Paraméter | Leírás | Alapérték |
| :--- | :--- | :---: |
| `BACKEND_URL` | Python backend Kubernetes Service URL | `http://python-backend:8080` |
| `REQUEST_INTERVAL` | Kéréscsoportok (batch-ek) közötti várakozás (mp) | `1` |
| `COMPUTE_DURATION` | Egy `/api/compute` számítás időtartama (mp) | `5` |
| `CONCURRENT_REQUESTS` | Egy batch-ben indított párhuzamos kérések száma | `3` |

### Elvégzett terhelési kísérletek

A ConfigMap módosítása után a környezeti változók frissítéséhez minden esetben újraindítottam a terhelésgenerátor Deploymentet:
```bash
kubectl apply -f k8s/load-generator-configmap.yaml
kubectl rollout restart deployment/python-load-generator -n lkt18y
```

| Kísérlet | `REQUEST_INTERVAL` | `COMPUTE_DURATION` | `CONCURRENT_REQUESTS` | Megfigyelt eredmény |
| :--- | :---: | :---: | :---: | :--- |
| **Low load** | `30` s | `1` s | `1` | Alacsony CPU terhelés, a HPA visszaállt 2 replikára |
| **Medium load** | `5` s | `3` s | `2` | Megnövekedett CPU terhelés, a HPA elkezdett skálázni |
| **High load** | `1` s | `10` s | `10` | Magas CPU terhelés, a HPA felskálázott 5 replikáig |

---

## 6. Resource management

Mindhárom Deployment tartalmaz CPU és memória `requests` és `limits` beállításokat (lásd a 2. fejezet táblázatát). Az erőforrás-fogyasztás monitorozása:

```bash
kubectl top pods -n lkt18y
kubectl top nodes
```

### Kötelező kérdések és válaszok (5. fejezet)

1. **Mi a különbség a CPU request és a CPU limit között?**
   A **CPU request** az a minimum CPU-kapacitás, amit a Kubernetes garantál a konténernek, és ami alapján a scheduler kiválasztja, melyik node-ra ütemezze a Podot. A **CPU limit** pedig a felső korlát, amelynél több CPU-időt a konténer akkor sem használhat fel, ha a node-on lenne szabad kapacitás.
2. **Mi történik, ha egy konténer több CPU-t próbál fogyasztani a limitjénél?**
   A konténer nem áll le és nem indul újra, hanem a Linux kernel visszafogja a futását, így a számítás lassabban halad tovább.
3. **Mi történik, ha egy konténer túllépi a memória limitjét?**
   A memóriát nem lehet lassítani, ezért a Linux kernel azonnal leállítja a konténert, amit a Kubernetes újraindítással próbál kezelni.
4. **Miért fontosak a CPU requestek a HPA számára?**
   A HPA a célkihasználtságot mindig a konténer **CPU request** értékéhez viszonyítva számolja ki. Ha nincs megadva CPU request, a HPA nem tud százalékos kihasználtságot számítani, és a skálázás nem működik.
5. **Melyik komponens fogyasztja a legtöbb CPU-t magas terhelésnél?**
   A python-backend, mivel az végzi a CPU-igényes számításokat. Az nginx-frontend csak továbbítja a kéréseket, a python-load-generator pedig főleg a válaszokra vár, így ezek alig használnak CPU-t.

---

## 7. HPA

A `python-hpa` (`autoscaling/v2`) a `python-backend` Deploymentet skálázza **2 és 5 replika** között **50%-os CPU-kihasználtsági cél** alapján.

### A CPU request, CPU utilization és a HPA kapcsolata

A Metrics Server folyamatosan méri a `python-backend` Podok CPU-használatát, a HPA pedig ezt hasonlítja össze a Podoknak beállított CPU requesttel. Ha az átlagos kihasználtság 50% fölé megy, a HPA új replikákat indít (legfeljebb 5-öt), hogy eloszoljon a terhelés. Ha a terhelés visszaesik 50% alá, a Kubernetes vár pár percet (hogy biztosan tartós legyen a csökkenés), majd visszaveszi a replikák számát egészen 2-ig.

### Elvégzett HPA kísérletek
- **A kísérlet (Minimum replikaszám):** Alacsony terhelésnél a `python-backend` 2 replikával fut.
- **B kísérlet (Felskálázás):** Magas terhelésnél a CPU erősen megugrott, a HPA automatikusan felskálázott 5 replikáig, és nem ment 5 fölé.
- **C kísérlet (Visszaskálázás):** Alacsony terhelésre váltva a CPU visszaesett, és pár perc múlva a HPA visszaskálázott 2 replikára.

```bash
kubectl get hpa -n lkt18y
kubectl describe hpa python-hpa -n lkt18y
kubectl top pods -n lkt18y
```

---

## 8. Fault tolerance

Mind a Python backend, mind az Nginx frontend esetében kipróbáltam, mi történik, ha kézzel törlök egy futó Podot:

```bash
kubectl delete pod <PYTHON-POD-NAME> -n lkt18y
kubectl delete pod <NGINX-POD-NAME> -n lkt18y
kubectl get pods -n lkt18y
```

- **Python backend:** Az egyik Pod törlése után a Kubernetes azonnal indított helyette egy újat másik névvel, közben az oldal végig elérhető maradt.
- **Nginx frontend:** A frontend Pod törlése után pár másodperccel elindult az új Pod, és az oldal újra működött.

### Kötelező elméleti kérdések és válaszok (7.3-as fejezet)

1. **Mi a Deployment szerepe?**
   A Deployment írja le, hogyan fusson az alkalmazás (image, replika, beállítások), kezeli a ReplicaSeteket, és segít a frissítésekben meg a visszaállításban.
2. **Mi a ReplicaSet szerepe?**
   A ReplicaSet figyeli a Podokat, és gondoskodik róla, hogy mindig a megadott számú Pod fusson. Ha valamelyik leáll vagy törlődik, azonnal indít helyette egy újat (más néven) .
3. **Mi a Service szerepe?**
   A Service egy állandó címet és DNS nevet ad a Podok elé (mivel a Podok IP-je változhat, ha újraindulnak), és elosztja a kéréseket a futó Podok között.
4. **Miért nem törik el végleg az alkalmazás egy Pod törlésekor?**
   Mert a Podok könnyen pótolhatók: ha egyet törlünk, a ReplicaSet rögtön indít egy újat helyette, a Service pedig már az új Podra küldi tovább a forgalmat.
5. **Mi történik a HPA replikaszámmal, amikor egy Python Pod törlődik?**
   A HPA által kért replikaszám nem változik, a ReplicaSet egyszerűen pótolja a hiányzó Podot, nagyon gyorsan visszaáll az eredeti darabszám. Amíg az új Pod elindul, a többi Podra kicsit több terhelés juthat.

---

## 9. Helm

A teljes alkalmazást becsomagoltam a `helm/webapp/` mappában lévő **`lkt18yhw`** Helm chartba. Mind a 8 Kubernetes erőforrás a `templates/` mappában van, a főbb beállításokat pedig a `values.yaml` fájlból lehet állítani a sablonok módosítása nélkül. A ConfigMap-okhoz `checksum/config` annotációt tettem, így `values.yaml` módosítás után a Podok automatikusan frissülnek. A namespace-t a Helm `--create-namespace` opciója hozza létre.

### Telepítés, frissítés és eltávolítás

```bash
# Chart ellenőrzése és renderelése
helm lint ./helm/webapp
helm template webapp ./helm/webapp --namespace lkt18y

# Telepítés vagy frissítés egy paranccsal (deploy.sh)
./deploy.sh

# Release ellenőrzése
helm list -n lkt18y
helm status webapp -n lkt18y
helm get values webapp -n lkt18y

# Eltávolítás
helm uninstall webapp -n lkt18y
```

### Mi törlődik `helm uninstall` esetén, és mi történik a namespace-szel?
A `helm uninstall webapp -n lkt18y` parancs letörli az alkalmazás összes erőforrását, amit a chart telepített, kivéve a namespace-t, mivel ez nem a chart része (--create-namespace kapcsoló hozta létre). Ezután a `./deploy.sh` újra gond nélkül telepíti az alkalmazást.

---

## 10. Test results

### Tesztesetek összefoglalása

| # | Teszt | Elvárt eredmény | Eredmény |
| :-: | :--- | :--- | :--- |
| 1 | Frontend elérése (`http://localhost:32318`) | Nginx visszaadja a HTML oldalt | Sikeres |
| 2 | `/api/message` hívása | Python JSON üzenetet ad vissza | Sikeres |
| 3 | `/api/info` többszöri hívása | Különböző backend `hostname`-ek láthatók (4 Pod) | Sikeres |
| 4 | `/api/compute` hívása | CPU-intenzív prímszám-számítás lefut | Sikeres |
| 5 | Backend replikák ellenőrzése | Legalább 2 Python Pod fut | Sikeres |
| 6 | Erőforrás-fogyasztás ellenőrzése (`kubectl top`) | CPU és memória metrikák elérhetők | Sikeres |
| 7 | Terhelésgenerátor növelése | Python CPU-kihasználtság jelentősen nő | Sikeres |
| 8 | HPA felskálázás megfigyelése | Replikaszám 2-ről max. 5-ig nő | Sikeres |
| 9 | Terhelés csökkentése | Replikaszám visszaskáláz 2-re | Sikeres |
| 10 | Python Pod manuális törlése | Kubernetes azonnal pótolja | Sikeres |
| 11 | Nginx Pod manuális törlése | Kubernetes azonnal pótolja | Sikeres |
| 12 | ConfigMap módosítása (HTML + load-gen) | Új konfiguráció érvénybe lép | Sikeres |
| 13 | Python image frissítése (`1.0` -> `2.0`) | Rolling update leállás nélkül | Sikeres |
| 14 | Telepítés Helm-mel (`./deploy.sh`) | Minden erőforrás sikeresen települ | Sikeres |
| 15 | Frissítés Helm-mel (`values.yaml` + `./deploy.sh`) | Konfiguráció frissül (`REVISION: 2`) | Sikeres |
| 16 | Eltávolítás Helm-mel (`helm uninstall`) | Release eltávolítva, újratelepíthető | Sikeres |

### Képernyőképek és terminálkimenetek

#### 1. Működő Nginx frontend
![Működő Nginx frontend](screenshots/02-frontend.png)

#### 2. Terheléselosztás – több különböző Python backend `hostname` (`/api/info`)
![Több különböző backend hostname](screenshots/03-load-balancing.png)

#### 3. CPU- és memóriafogyasztás magas terhelés közben (`kubectl top pods`)
![CPU fogyasztás magas terhelésnél](screenshots/04-cpu-top.png)

#### 4. HPA felskálázás 2-ről 5 replikára (High load)
![HPA scale up 5 replikára](screenshots/05-hpa-scaleup.png)

#### 5. HPA visszaskálázás 2 replikára (Low load)
![HPA scale down 2 replikára](screenshots/06-hpa-scaledown.png)

#### 6. Közepes terhelés (Medium load)
![Közepes terhelés](screenshots/06b-medium-load.png)

#### 7. Hibatűrés – Python és Nginx Podok törlése és automatikus helyreállása
![Python Pod törlés és helyreállás](screenshots/07a-fault-python.png)
![Nginx Pod törlés és helyreállás](screenshots/07b-fault-nginx.png)

#### 8. Konfiguráció és alkalmazás frissítése (HTML ConfigMap + Python `2.0` rolling update)
![Frissített Nginx HTML](screenshots/08a-updated-html.png)
![Python 2.0 rolling update](screenshots/08-rolling-update.png)

#### 9. Helm validálás, telepítés, upgrade, uninstall és újratelepítés
![Helm lint és template](screenshots/09a-helm-install.png)
![Helm telepítés deploy.sh](screenshots/09b-helm-install.png)
![Helm status](screenshots/09c-helm-inspect.png)
![Helm upgrade REVISION 2](screenshots/10-helm-upgrade.png)
![Helm uninstall](screenshots/11-helm-uninstall.png)
![Helm újratelepítés](screenshots/12-helm-redeploy.png)
