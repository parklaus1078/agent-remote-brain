#!/bin/sh
# UserPromptSubmit → save the turn-start repo state so check-sync judges only
# this turn's delta.
exec brain snapshot
