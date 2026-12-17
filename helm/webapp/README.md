# lkt18yhw Helm Chart

Ez a Helm chart telepíti a kétretegű Nginx + Python alkalmazást, a terhelésgenerátort és a HPA-t az `lkt18y` namespace-be.

## Telepítés / Frissítés

```bash
helm upgrade --install webapp ./helm/webapp --namespace lkt18y --create-namespace
```

## Eltávolítás

```bash
helm uninstall webapp -n lkt18y
```

