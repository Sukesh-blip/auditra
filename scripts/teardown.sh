#!/bin/bash
# Deletes everything in the resource group. Run only on/after Dec 31.
source "$(dirname "$0")/env.sh"
read -p "Delete resource group $RG and everything in it? (type yes) " ans
[ "$ans" = "yes" ] && az group delete --name "$RG" --yes --no-wait
