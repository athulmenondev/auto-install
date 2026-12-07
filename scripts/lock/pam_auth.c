/* pam_auth - tiny PAM password checker for ricelock.
 * Usage: echo "password" | pam_auth <username>
 * Exit 0 = authenticated, 1 = failed, other = error.
 */
#include <security/pam_appl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

struct pw_ctx { const char *password; };

static int conv_fn(int num_msg, const struct pam_message **msg,
                   struct pam_response **resp, void *appdata_ptr) {
    struct pam_response *reply = calloc((size_t)num_msg, sizeof(*reply));
    if (!reply) return PAM_CONV_ERR;
    struct pw_ctx *ctx = (struct pw_ctx *)appdata_ptr;
    for (int i = 0; i < num_msg; i++) {
        if (msg[i]->msg_style == PAM_PROMPT_ECHO_OFF ||
            msg[i]->msg_style == PAM_PROMPT_ECHO_ON) {
            reply[i].resp = strdup(ctx->password ? ctx->password : "");
            reply[i].resp_retcode = 0;
        } else {
            reply[i].resp = NULL;
            reply[i].resp_retcode = 0;
        }
    }
    *resp = reply;
    return PAM_SUCCESS;
}

int main(int argc, char **argv) {
    if (argc < 3) {
        /* argv[1]=user, password on stdin */
    }
    if (argc < 2) return 2;
    const char *user = argv[1];
    const char *service = (argc >= 3) ? argv[2] : "login";

    char pass[4096];
    if (!fgets(pass, sizeof(pass), stdin)) return 2;
    size_t len = strlen(pass);
    while (len > 0 && (pass[len - 1] == '\n' || pass[len - 1] == '\r')) {
        pass[--len] = '\0';
    }

    struct pw_ctx ctx = { pass };
    struct pam_conv pc = { conv_fn, &ctx };
    pam_handle_t *pamh = NULL;

    int rc = pam_start(service, user, &pc, &pamh);
    if (rc != PAM_SUCCESS) return 3;

    rc = pam_authenticate(pamh, 0);
    if (rc == PAM_SUCCESS) {
        int rc2 = pam_acct_mgmt(pamh, 0);
        if (rc2 != PAM_SUCCESS) rc = rc2;
    }
    pam_end(pamh, rc);
    /* clear password from memory */
    memset(pass, 0, sizeof(pass));
    return (rc == PAM_SUCCESS) ? 0 : 1;
}
