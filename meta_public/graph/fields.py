"""Graph API field bundles — chỉ request field cần thiết để giảm quota."""

PAGE_POST_FIELDS = ",".join(
    [
        "id",
        "message",
        "story",
        "created_time",
        "permalink_url",
        "full_picture",
        "status_type",
        "shares",
        "attachments{title,description,url,media_type}",
        "comments.limit(0).summary(true)",
        "reactions.limit(0).summary(true)",
    ]
)

PAGE_METADATA_FIELDS = "id,name,username,link,fan_count,followers_count"

# PPCA không trả comment id. Không xin field `from` để tránh PII người bình luận.
PAGE_COMMENT_FIELDS = "id,message,created_time,like_count,comment_count,parent{id}"

PAGE_SEARCH_FIELDS = "id,name,link,verification_status,location"
