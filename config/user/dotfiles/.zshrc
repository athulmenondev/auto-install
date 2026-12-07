# If you come from bash you might have to change your $PATH.
# export PATH=$HOME/bin:$HOME/.local/bin:/usr/local/bin:$PATH

# Path to your Oh My Zsh installation.
export ZSH="$HOME/.oh-my-zsh"

#######################################
# THEME
#######################################
ZSH_THEME="agnoster"

#######################################
# OH MY ZSH SETTINGS
#######################################

# CASE_SENSITIVE="true"
# HYPHEN_INSENSITIVE="true"

# zstyle ':omz:update' mode reminder

#######################################
# PLUGINS
#######################################
plugins=(git)

#######################################
# LOAD OH MY ZSH
#######################################
source $ZSH/oh-my-zsh.sh

#######################################
# USER CONFIGURATION
#######################################

# Aliases
alias ls="lsd"
alias fastf="__HOME__/Files/Scripts/myfetch.sh"

# PATH
export PATH="$HOME/.local/bin:$PATH"

#######################################
# GPG FIX
#######################################
export GPG_TTY=$(tty)

#######################################
# NVM (Lazy Loading for faster startup)
#######################################
export NVM_DIR="$HOME/.nvm"

nvm() {
  unset -f nvm
  [ -s "$NVM_DIR/nvm.sh" ] && source "$NVM_DIR/nvm.sh"
  nvm "$@"
}

#######################################
# CONDA (Lazy Loading - BIG SPEED BOOST)
#######################################
conda() {
  unset -f conda
  source __HOME__/miniconda3/etc/profile.d/conda.sh
  conda "$@"
}

export PATH="$HOME/.npm-global/bin:$PATH"

# Added by LM Studio CLI (lms)
export PATH="$PATH:__HOME__/.lmstudio/bin"
# End of LM Studio CLI section

# The next line updates PATH for the Google Cloud SDK.
if [ -f '__HOME__/Downloads/google-cloud-sdk/path.zsh.inc' ]; then . '__HOME__/Downloads/google-cloud-sdk/path.zsh.inc'; fi

# The next line enables shell command completion for gcloud.
if [ -f '__HOME__/Downloads/google-cloud-sdk/completion.zsh.inc' ]; then . '__HOME__/Downloads/google-cloud-sdk/completion.zsh.inc'; fi


export PATH="$HOME/Softwares/google-cloud-sdk/bin:$PATH"





export ANDROID_HOME=$HOME/Android/Sdk
export PATH=$PATH:$ANDROID_HOME/emulator
export PATH=$PATH:$ANDROID_HOME/platform-tools



#test

lexbuild() {
    lex "$1"
    gcc lex.yy.c -lfl -o a.out
    rm -rf lex.yy.c
}


#alias omni-claude='ANTHROPIC_BASE_URL=http://localhost:20128 \
#ANTHROPIC_AUTH_TOKEN=sk-12d67ec244ad11c6-95ba37-a7ce667e \
#ANTHROPIC_MODEL=auto \
#claude'

eval "$(/home/linuxbrew/.linuxbrew/bin/brew shellenv zsh)"

#THIS MUST BE AT THE END OF THE FILE FOR SDKMAN TO WORK!!!
export SDKMAN_DIR="$HOME/.sdkman"
[[ -s "$HOME/.sdkman/bin/sdkman-init.sh" ]] && source "$HOME/.sdkman/bin/sdkman-init.sh"

# opencode
export PATH=__HOME__/.opencode/bin:$PATH


# Added by Antigravity CLI installer
export PATH="__HOME__/.local/bin:$PATH"
